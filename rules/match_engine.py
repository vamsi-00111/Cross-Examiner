"""Three-way match engine (Invoice <-> PO <-> GRN) with supporting-document checks.

Design notes
------------
* Every raw field is normalized exactly once (header -> `_Header`, lines -> `_Line`,
  GRNs -> `_GrnAgg`) and the normalized objects are shared by all validators.
* Normalizer failures never crash the engine; unparseable values become `None`
  and are reported as issues where they matter.
* Money is rounded ROUND_HALF_UP (not banker's rounding) to 2 dp.
* Payable is only approved when both a PO and at least one GRN exist.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from schemas.snapshots import Issue, MatchResult, PackSnapshot, Route
from rules.normalize import (
    normalize_amount, normalize_batch, normalize_date, normalize_document_number,
    normalize_gst_rate, normalize_gstin, normalize_hsn, normalize_identifier,
    normalize_quantity, normalize_sku, normalize_uom, normalize_vehicle_number,
)

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
CENT = Decimal("0.01")
TOL = Decimal("1.00")                   # absolute rupee tolerance for math checks
EWAY_THRESHOLD = Decimal("50000.00")    # consignment value above which E-Way Bill is expected

_IRN_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_EWB_RE = re.compile(r"^\d{12}$")
_FAILED_COA = frozenset({"FAIL", "FAILED", "REJECT", "REJECTED", "OOS"})
_DOC_NUMBER_KEYS = (
    "invoice_number", "po_number", "grn_number", "eway_bill_number", "irn",
    "lr_number", "certificate_number", "document_number",
)
_DOC_TYPE_ALIASES = {
    "invoice": "tax_invoice", "taxinvoice": "tax_invoice", "tax invoice": "tax_invoice",
    "einvoice": "e_invoice", "e-invoice": "e_invoice",
    "ewaybill": "eway_bill", "e_way_bill": "eway_bill", "e-way bill": "eway_bill",
    "lr": "lorry_receipt", "lorry receipt": "lorry_receipt",
    "coa": "quality_certificate", "certificate_of_analysis": "quality_certificate",
    "packinglist": "packing_list", "packing list": "packing_list",
    "creditnote": "credit_note", "debitnote": "debit_note",
}

# Fraud / compliance / quality signals -> investigation instead of ordinary review
_INVESTIGATE_CODES = frozenset({
    "DUPLICATE_DOCUMENT_DETECTED",
    "SUPPLIER_GSTIN_MISMATCH", "BUYER_GSTIN_MISMATCH",
    "INVALID_IRN_FORMAT", "EINVOICE_IRN_MISMATCH", "EINVOICE_NUMBER_MISMATCH",
    "EINVOICE_VALUE_MISMATCH", "EINVOICE_GSTIN_MISMATCH", "EINVOICE_BUYER_GSTIN_MISMATCH",
    "COA_QUALITY_FAILED",
})


# --------------------------------------------------------------------------- #
# Safe normalization helpers (never raise)
# --------------------------------------------------------------------------- #
def _safe(fn, value):
    if value is None:
        return None
    try:
        return fn(value)
    except (InvalidOperation, ValueError, TypeError, ArithmeticError, AttributeError):
        return None


def _amt(v): return _safe(normalize_amount, v)
def _qty(v): return _safe(normalize_quantity, v)
def _rate(v): return _safe(normalize_gst_rate, v)
def _docnum(v): return _safe(normalize_document_number, v)
def _gstin(v): return _safe(normalize_gstin, v)
def _sku(v): return _safe(normalize_sku, v)
def _batch(v): return _safe(normalize_batch, v)
def _hsn(v): return _safe(normalize_hsn, v)
def _uom(v): return _safe(normalize_uom, v)
def _veh(v): return _safe(normalize_vehicle_number, v)
def _ident(v): return _safe(normalize_identifier, v)


def _to_date(value: Any) -> date | None:
    """Parse any supported date representation to a `date` (None if unparseable)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    norm = _safe(normalize_date, value)
    if isinstance(norm, datetime):
        return norm.date()
    if isinstance(norm, date):
        return norm
    if isinstance(norm, str):
        try:
            return date.fromisoformat(norm[:10])
        except ValueError:
            return None
    return None


def _dec(value: Any, default: Decimal = ZERO) -> Decimal:
    """Coerce tolerance-like config values (None / float / str) to Decimal."""
    if value is None:
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return default


def _q(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _hsn_compatible(a: str, b: str) -> bool:
    """HSN digits vary by turnover (4/6/8); treat prefix-compatible codes as equal."""
    a, b = str(a), str(b)
    return a.startswith(b) or b.startswith(a)


def _pick_doc(docs: list[dict[str, Any]], key: str, ref: str | None) -> dict[str, Any]:
    """Prefer the document whose number equals `ref`; otherwise the first."""
    if ref:
        for d in docs:
            if _docnum(d.get(key)) == ref:
                return d
    return docs[0]


# --------------------------------------------------------------------------- #
# Internal structures
# --------------------------------------------------------------------------- #
class _Collector:
    """Issue sink with optional de-duplication and O(1) blocking-code lookup."""
    __slots__ = ("items", "blocking", "_seen")

    def __init__(self) -> None:
        self.items: list[Issue] = []
        self.blocking: set[str] = set()
        self._seen: set[tuple[str, Any]] = set()

    def add(self, code: str, severity: str, message: str,
            evidence: dict[str, Any] | None = None, key: Any = None) -> None:
        if key is not None:
            marker = (code, key)
            if marker in self._seen:
                return
            self._seen.add(marker)
        if severity == "block":
            self.blocking.add(code)
        if evidence:
            self.items.append(Issue(code=code, severity=severity, message=message, evidence=evidence))
        else:
            self.items.append(Issue(code=code, severity=severity, message=message))


@dataclass(slots=True)
class _Header:
    number: str | None
    date: date | None
    po_number: str | None
    supplier_gstin: str | None
    buyer_gstin: str | None
    raw_supplier_gstin: Any
    raw_buyer_gstin: Any
    total: Decimal | None
    subtotal: Decimal | None
    round_off: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    cess: Decimal
    total_tax: Decimal | None
    eway_ref: str | None
    irn: str | None


@dataclass(slots=True)
class _Line:
    idx: int
    description: Any
    sku: str | None
    batch: str | None
    qty: Decimal | None
    price: Decimal | None
    price_derived: bool
    discount: Decimal
    taxable: Decimal | None
    rate: Decimal | None
    tax_amt: Decimal | None
    total: Decimal | None
    hsn: str | None
    uom: str | None


@dataclass(slots=True)
class _GrnAgg:
    accepted: Decimal = ZERO
    rejected: Decimal = ZERO
    earliest_expiry: date | None = None
    batches: set = field(default_factory=set)


@dataclass(slots=True)
class _Ctx:
    pack: PackSnapshot
    c: _Collector
    hdr: _Header
    lines: list[_Line]
    docs: dict[str, list[dict[str, Any]]]
    grns: list[Any]
    grn_dates: list[tuple[Any, date | None]]
    grn_vehicles: set[str]
    products: dict[str, Any]


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
class MatchEngine:
    def __init__(self, reference_date: date | None = None):
        # Defaults to today; pass a fixed date during unit testing
        self.today = reference_date or date.today()

    # ------------------------------------------------------------------ #
    # Entry point
    # ------------------------------------------------------------------ #
    def evaluate(self, pack: PackSnapshot) -> MatchResult:
        c = _Collector()
        docs, checked_docs = self._index_documents(pack, c)

        self._check_duplicates(pack, c)
        self._check_extraction_confidence(pack, c)

        invoices = docs.get("tax_invoice", [])
        if not invoices:
            c.add("MISSING_INVOICE", "block", "No Tax Invoice found in the document pack.")
            return self._build_result(c, ZERO, ZERO, ZERO, [], checked_docs)

        if len(invoices) > 1:
            c.add("MULTIPLE_INVOICES_IN_PACK", "block",
                  f"Found {len(invoices)} Tax Invoices in one pack; expected 1.",
                  {"invoice_numbers": [i.get("invoice_number") for i in invoices]})

        invoice = invoices[0]
        hdr = self._parse_header(invoice)
        lines = self._normalize_lines(invoice, c)
        grns = self._dedupe_grns(pack, c)
        ctx = _Ctx(
            pack=pack, c=c, hdr=hdr, lines=lines, docs=docs, grns=grns,
            grn_dates=[(g, _to_date(getattr(g, "received_date", None))) for g in grns],
            grn_vehicles={v for g in grns if getattr(g, "vehicle_no", None) and (v := _veh(g.vehicle_no))},
            products=pack.products or {},
        )

        if not pack.po:
            c.add("MISSING_PO", "block", "Reference Purchase Order (PO) is missing.",
                  {"invoice_po_ref": hdr.po_number})
        if not grns:
            c.add("MISSING_GRN", "block",
                  "No Goods Receipt Note (GRN) recorded yet. Waiting for warehouse receipt.")

        self._validate_header_basics(ctx)
        self._validate_header_cross_refs(ctx)
        self._validate_invoice_math_and_gst(ctx)

        self._validate_e_invoice(ctx)
        self._validate_eway_bill(ctx)
        self._validate_lorry_receipt(ctx)
        self._validate_packing_list(ctx)
        self._validate_quality_certificates(ctx)
        note_adjustment, credit_total = self._validate_credit_debit_notes(ctx)

        line_results, payable, debit_note = self._validate_lines_3way(ctx)

        raw_payable = payable + note_adjustment
        if raw_payable < 0:
            c.add("NOTE_ADJUSTMENT_EXCEEDS_PAYABLE", "block",
                  "Credit notes exceed the approved payable amount.",
                  {"approved_payable": str(payable), "net_note_adjustment": str(note_adjustment)})
        if credit_total > 0 and debit_note > 0:
            c.add("POSSIBLE_DOUBLE_ADJUSTMENT", "info",
                  "Credit notes exist and a debit note is also suggested; confirm they do not cover the same shortfall.",
                  {"credit_total": str(credit_total), "suggested_debit_note": str(debit_note)})

        return self._build_result(
            c, hdr.total or ZERO, _q(max(ZERO, raw_payable)), debit_note, line_results, checked_docs,
        )

    # ------------------------------------------------------------------ #
    # Parsing / indexing (each raw value normalized exactly once)
    # ------------------------------------------------------------------ #
    def _index_documents(
        self, pack: PackSnapshot, c: _Collector
    ) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
        docs: dict[str, list[dict[str, Any]]] = {}
        checked: list[str] = []
        for i, doc in enumerate(pack.documents or []):
            if not isinstance(doc, dict):
                c.add("MALFORMED_DOCUMENT", "block", f"Document #{i + 1} in the pack is not a valid record.",
                      key=i)
                continue
            raw_type = str(doc.get("document_type") or "unknown").strip().lower()
            dtype = _DOC_TYPE_ALIASES.get(raw_type, raw_type)
            docs.setdefault(dtype, []).append(doc)
            number = next((doc[k] for k in _DOC_NUMBER_KEYS if doc.get(k)), "unknown")
            checked.append(f"{dtype}:{number}")
        return docs, checked

    def _dedupe_grns(self, pack: PackSnapshot, c: _Collector) -> list[Any]:
        seen: set[str] = set()
        out: list[Any] = []
        for g in pack.grns or []:
            num = _docnum(getattr(g, "grn_number", None))
            if num:
                if num in seen:
                    c.add("DUPLICATE_GRN_IN_PACK", "block",
                          f"GRN {num} appears more than once in the pack; quantities would be double counted.",
                          {"grn_number": num}, key=num)
                    continue
                seen.add(num)
            out.append(g)
        return out

    @staticmethod
    def _parse_header(inv: dict[str, Any]) -> _Header:
        tax = inv.get("tax_details")
        if not isinstance(tax, dict):
            tax = {}
        zero_if_none = lambda v: v if v is not None else ZERO  # noqa: E731
        return _Header(
            number=_docnum(inv.get("invoice_number")),
            date=_to_date(inv.get("invoice_date")),
            po_number=_docnum(inv.get("po_number")),
            supplier_gstin=_gstin(inv.get("supplier_gstin")),
            buyer_gstin=_gstin(inv.get("buyer_gstin")),
            raw_supplier_gstin=inv.get("supplier_gstin"),
            raw_buyer_gstin=inv.get("buyer_gstin"),
            total=_amt(inv.get("total_amount")),
            subtotal=_amt(inv.get("subtotal")),
            round_off=zero_if_none(_amt(inv.get("round_off"))),
            cgst=zero_if_none(_amt(tax.get("cgst"))),
            sgst=zero_if_none(_amt(tax.get("sgst"))),
            igst=zero_if_none(_amt(tax.get("igst"))),
            cess=zero_if_none(_amt(tax.get("cess"))),
            total_tax=_amt(tax.get("total_tax")),
            eway_ref=_docnum(inv.get("eway_bill_number")),
            irn=_ident(inv.get("irn")),
        )

    @staticmethod
    def _normalize_lines(inv: dict[str, Any], c: _Collector) -> list[_Line]:
        raw_lines = inv.get("lines")
        if not isinstance(raw_lines, (list, tuple)):
            raw_lines = []
        out: list[_Line] = []
        for idx, raw in enumerate(raw_lines, start=1):
            if not isinstance(raw, dict):
                c.add("MALFORMED_INVOICE_LINE", "block", f"Invoice line {idx} is not a valid record.",
                      {"line_index": idx}, key=idx)
                continue
            qty = _qty(raw.get("quantity"))
            price = _amt(raw.get("unit_price"))
            taxable = _amt(raw.get("taxable_value"))
            disc = _amt(raw.get("discount_amount"))
            if disc is None:
                disc = _amt(raw.get("discount"))
            disc = disc if disc is not None else ZERO
            derived = False
            if price is None and taxable is not None and qty is not None and qty > 0:
                price = (taxable + disc) / qty
                derived = True
            out.append(_Line(
                idx=idx, description=raw.get("description"),
                sku=_sku(raw.get("item_code")), batch=_batch(raw.get("batch_number")),
                qty=qty, price=price, price_derived=derived, discount=disc,
                taxable=taxable, rate=_rate(raw.get("tax_rate")),
                tax_amt=_amt(raw.get("tax_amount")), total=_amt(raw.get("total_amount")),
                hsn=_hsn(raw.get("hsn_code")), uom=_uom(raw.get("unit")),
            ))
        return out

    # ------------------------------------------------------------------ #
    # Pack-level checks
    # ------------------------------------------------------------------ #
    @staticmethod
    def _check_duplicates(pack: PackSnapshot, c: _Collector) -> None:
        if pack.duplicate_hits:
            c.add("DUPLICATE_DOCUMENT_DETECTED", "block",
                  "One or more documents match previously processed records.",
                  {"hits": pack.duplicate_hits})

    @staticmethod
    def _check_extraction_confidence(pack: PackSnapshot, c: _Collector) -> None:
        threshold = _dec(pack.confidence_threshold)
        for doc in pack.documents or []:
            if not isinstance(doc, dict):
                continue
            # `is None` (not `or`): a confidence of 0 is a real, failing value
            raw = doc.get("confidence")
            if raw is None:
                raw = doc.get("extraction_confidence")
            if raw is None:
                continue
            try:
                conf = Decimal(str(raw))
            except InvalidOperation:
                c.add("INVALID_CONFIDENCE_VALUE", "block",
                      f"Extraction confidence '{raw}' is not numeric.",
                      {"doc_type": doc.get("document_type")})
                continue
            if conf > ONE and threshold <= ONE:   # scores supplied as 0-100
                conf = conf / HUNDRED
            if conf < threshold:
                c.add("LOW_OCR_CONFIDENCE", "block",
                      f"Extraction confidence ({conf}) is below threshold ({threshold}).",
                      {"doc_type": doc.get("document_type") or doc.get("doc_type"),
                       "document_number": doc.get("document_number") or doc.get("invoice_number"),
                       "confidence": str(conf)})

    # ------------------------------------------------------------------ #
    # Header validations
    # ------------------------------------------------------------------ #
    def _validate_header_basics(self, ctx: _Ctx) -> None:
        c, h = ctx.c, ctx.hdr
        if not h.number:
            c.add("MISSING_INVOICE_NUMBER", "block", "Invoice number is missing.")
        if h.total is None:
            c.add("MISSING_INVOICE_TOTAL", "block", "Invoice total_amount is missing or unreadable.")
        elif h.total <= 0:
            c.add("NON_POSITIVE_INVOICE_TOTAL", "block", "Invoice total_amount must be greater than zero.",
                  {"total": str(h.total)})
        if h.date is None:
            c.add("MISSING_INVOICE_DATE", "block", "Invoice date is missing or unreadable.")
        elif h.date > self.today:
            c.add("INVOICE_DATE_IN_FUTURE", "block", "Invoice date is in the future.",
                  {"invoice_date": h.date.isoformat(), "today": self.today.isoformat()})
        if abs(h.round_off) > ONE:
            c.add("ROUND_OFF_EXCEEDS_LIMIT", "info", "Round-off is larger than ₹1.",
                  {"round_off": str(h.round_off)})
        for label, raw, norm in (("supplier", h.raw_supplier_gstin, h.supplier_gstin),
                                 ("buyer", h.raw_buyer_gstin, h.buyer_gstin)):
            if norm is None and raw is not None and str(raw).strip():
                c.add("INVALID_GSTIN_FORMAT", "block", f"Invoice {label} GSTIN is not a valid GSTIN.",
                      {"party": label, "value": str(raw)}, key=label)

    def _validate_header_cross_refs(self, ctx: _Ctx) -> None:
        c, h, pack = ctx.c, ctx.hdr, ctx.pack
        po = pack.po
        if po:
            po_num = _docnum(po.po_number)
            po_sup = _gstin(po.supplier_gstin)
            po_buy = _gstin(po.buyer_gstin)
            po_date = _to_date(po.po_date)

            if not h.po_number:
                c.add("INVOICE_PO_REF_MISSING", "info", "Invoice does not reference a PO number.",
                      {"reference_po": po_num})
            elif po_num and h.po_number != po_num:
                c.add("PO_NUMBER_MISMATCH", "block", "Invoice PO number does not match reference PO.",
                      {"invoice_po": h.po_number, "reference_po": po_num})
            if h.supplier_gstin and po_sup and h.supplier_gstin != po_sup:
                c.add("SUPPLIER_GSTIN_MISMATCH", "block", "Invoice Supplier GSTIN differs from PO Supplier GSTIN.",
                      {"invoice_gstin": h.supplier_gstin, "po_gstin": po_sup})
            if h.buyer_gstin and po_buy and h.buyer_gstin != po_buy:
                c.add("BUYER_GSTIN_MISMATCH", "block", "Invoice Buyer GSTIN differs from PO Buyer GSTIN.",
                      {"invoice_gstin": h.buyer_gstin, "po_gstin": po_buy})
            if h.date and po_date and h.date < po_date:
                c.add("INVOICE_BEFORE_PO_DATE", "block", "Invoice date precedes Purchase Order date.",
                      {"invoice_date": h.date.isoformat(), "po_date": po_date.isoformat()})

        for grn, gdate in ctx.grn_dates:
            if gdate is None:
                continue
            if h.date and gdate < h.date:
                c.add("GRN_BEFORE_INVOICE_DATE", "info",
                      f"GRN {getattr(grn, 'grn_number', None)} date is earlier than Invoice date.",
                      {"grn_number": getattr(grn, "grn_number", None),
                       "grn_date": gdate.isoformat(), "invoice_date": _iso(h.date)})
            if gdate > self.today:
                c.add("GRN_DATE_IN_FUTURE", "info",
                      f"GRN {getattr(grn, 'grn_number', None)} is dated in the future.",
                      {"grn_date": gdate.isoformat()}, key=getattr(grn, "grn_number", None))

    def _validate_invoice_math_and_gst(self, ctx: _Ctx) -> None:
        c, h = ctx.c, ctx.hdr

        if min(h.cgst, h.sgst, h.igst, h.cess) < 0:
            c.add("NEGATIVE_TAX_AMOUNT", "block", "Invoice contains a negative tax component.",
                  {"cgst": str(h.cgst), "sgst": str(h.sgst), "igst": str(h.igst), "cess": str(h.cess)})

        has_split = h.cgst > 0 or h.sgst > 0
        if h.igst > 0 and has_split:
            c.add("INVALID_GST_COMBINATION", "block", "Invoice charges both IGST and CGST/SGST simultaneously.",
                  {"cgst": str(h.cgst), "sgst": str(h.sgst), "igst": str(h.igst)})
        if has_split and abs(h.cgst - h.sgst) > TOL:
            c.add("CGST_SGST_UNEQUAL", "block", "CGST and SGST amounts must be equal.",
                  {"cgst": str(h.cgst), "sgst": str(h.sgst)})

        if h.supplier_gstin and h.buyer_gstin:
            sup_state, buy_state = h.supplier_gstin[:2], h.buyer_gstin[:2]
            if sup_state == buy_state and h.igst > 0:
                c.add("GST_STATE_TYPE_MISMATCH", "block", "Same-state GSTINs should charge CGST+SGST, not IGST.",
                      {"supplier_state": sup_state, "buyer_state": buy_state, "igst": str(h.igst)})
            elif sup_state != buy_state and has_split:
                c.add("GST_STATE_TYPE_MISMATCH", "block", "Inter-state GSTINs should charge IGST, not CGST/SGST.",
                      {"supplier_state": sup_state, "buyer_state": buy_state,
                       "cgst": str(h.cgst), "sgst": str(h.sgst)})

        computed_tax = h.cgst + h.sgst + h.igst + h.cess
        if h.total_tax is not None and abs(computed_tax - h.total_tax) > TOL:
            c.add("TAX_COMPONENT_SUM_MISMATCH", "block",
                  "Sum of CGST/SGST/IGST/Cess does not match header total_tax.",
                  {"computed": str(computed_tax), "declared": str(h.total_tax)})

        effective_tax = h.total_tax if h.total_tax is not None else computed_tax
        if h.subtotal is not None and h.total is not None:
            expected = h.subtotal + effective_tax + h.round_off
            if abs(expected - h.total) > TOL:
                c.add("INVOICE_HEADER_TOTAL_MISMATCH", "block",
                      "Invoice subtotal + tax + round_off does not equal total_amount.",
                      {"expected": str(expected), "declared": str(h.total)})

    # ------------------------------------------------------------------ #
    # Supporting documents
    # ------------------------------------------------------------------ #
    def _validate_e_invoice(self, ctx: _Ctx) -> None:
        docs = ctx.docs.get("e_invoice", [])
        if not docs:
            return
        c, h = ctx.c, ctx.hdr
        if len(docs) > 1:
            c.add("MULTIPLE_EINVOICES_ATTACHED", "info", f"{len(docs)} E-Invoices attached; validating the best match.")
        e = _pick_doc(docs, "invoice_number", h.number)

        irn = _ident(e.get("irn"))
        if not irn or not _IRN_RE.match(str(irn)):
            c.add("INVALID_IRN_FORMAT", "block", "E-Invoice IRN is missing or not a valid 64-character hash.",
                  {"irn": e.get("irn")})
        elif h.irn and str(h.irn).lower() != str(irn).lower():
            c.add("EINVOICE_IRN_MISMATCH", "block", "IRN on Tax Invoice differs from the E-Invoice IRN.",
                  {"tax_invoice": h.irn, "e_invoice": irn})

        e_num = _docnum(e.get("invoice_number"))
        if h.number and e_num and h.number != e_num:
            c.add("EINVOICE_NUMBER_MISMATCH", "block", "E-Invoice number does not match Tax Invoice number.",
                  {"tax_invoice": h.number, "e_invoice": e_num})

        e_val = _amt(e.get("total_invoice_value"))
        if e_val is None:
            e_val = _amt(e.get("total_amount"))
        if h.total is not None and e_val is not None and abs(h.total - e_val) > TOL:
            c.add("EINVOICE_VALUE_MISMATCH", "block",
                  "E-Invoice total value differs from Tax Invoice total_amount.",
                  {"tax_invoice": str(h.total), "e_invoice": str(e_val)})

        e_seller = _gstin(e.get("seller_gstin") or e.get("supplier_gstin"))
        if e_seller and h.supplier_gstin and e_seller != h.supplier_gstin:
            c.add("EINVOICE_GSTIN_MISMATCH", "block",
                  "E-Invoice seller GSTIN does not match Tax Invoice supplier GSTIN.",
                  {"tax_invoice": h.supplier_gstin, "e_invoice": e_seller})
        e_buyer = _gstin(e.get("buyer_gstin"))
        if e_buyer and h.buyer_gstin and e_buyer != h.buyer_gstin:
            c.add("EINVOICE_BUYER_GSTIN_MISMATCH", "block",
                  "E-Invoice buyer GSTIN does not match Tax Invoice buyer GSTIN.",
                  {"tax_invoice": h.buyer_gstin, "e_invoice": e_buyer})

    def _validate_eway_bill(self, ctx: _Ctx) -> None:
        c, h, pack = ctx.c, ctx.hdr, ctx.pack
        docs = ctx.docs.get("eway_bill", [])
        inv_val = h.total or ZERO

        if not docs:
            if inv_val > EWAY_THRESHOLD:
                c.add("MISSING_EWAY_BILL", "info",
                      "Invoice exceeds ₹50,000 threshold and no E-Way Bill was attached.",
                      {"invoice_total": str(inv_val)})
            return

        if len(docs) > 1:
            c.add("MULTIPLE_EWAY_BILLS_ATTACHED", "info", f"{len(docs)} E-Way Bills attached; validating the best match.")
        ewb = _pick_doc(docs, "eway_bill_number", h.eway_ref)

        ewb_num = _docnum(ewb.get("eway_bill_number"))
        if ewb_num and not _EWB_RE.match(str(ewb_num)):
            c.add("INVALID_EWAY_BILL_FORMAT", "info", "E-Way Bill number is not a 12-digit number.",
                  {"eway_bill": ewb_num})
        if h.eway_ref and ewb_num and h.eway_ref != ewb_num:
            c.add("EWAY_BILL_NUMBER_MISMATCH", "block",
                  "E-Way Bill number on invoice does not match attached E-Way Bill.",
                  {"invoice_ref": h.eway_ref, "eway_bill": ewb_num})

        ewb_val = _amt(ewb.get("total_value"))
        tol_pct = _dec(pack.eway_value_tolerance_pct)
        if inv_val > 0 and ewb_val is not None:
            diff_pct = abs(inv_val - ewb_val) / inv_val * HUNDRED
            if diff_pct > tol_pct:
                c.add("EWAY_BILL_VALUE_MISMATCH", "block",
                      f"E-Way Bill value variance ({diff_pct:.2f}%) exceeds tolerance ({tol_pct}%).",
                      {"invoice_total": str(inv_val), "eway_total": str(ewb_val)})

        ewb_veh = _veh(ewb.get("vehicle_number"))
        if ewb_veh and ctx.grn_vehicles and ewb_veh not in ctx.grn_vehicles:
            c.add("VEHICLE_NUMBER_MISMATCH", "info", "E-Way Bill vehicle number does not match GRN recorded vehicle.",
                  {"eway_vehicle": ewb_veh, "grn_vehicles": sorted(ctx.grn_vehicles)})

        valid_until = _to_date(ewb.get("valid_until"))
        if valid_until:
            for grn, gdate in ctx.grn_dates:
                if gdate and gdate > valid_until:
                    c.add("EWAY_BILL_EXPIRED_BEFORE_RECEIPT", "info",
                          f"E-Way Bill expired ({valid_until.isoformat()}) before GRN "
                          f"{getattr(grn, 'grn_number', None)} receipt ({gdate.isoformat()}).",
                          {"valid_until": valid_until.isoformat(), "grn_date": gdate.isoformat()})

    def _validate_lorry_receipt(self, ctx: _Ctx) -> None:
        c, h = ctx.c, ctx.hdr
        for lr in ctx.docs.get("lorry_receipt", []):
            lr_veh = _veh(lr.get("vehicle_number"))
            if lr_veh and ctx.grn_vehicles and lr_veh not in ctx.grn_vehicles:
                c.add("LR_GRN_VEHICLE_MISMATCH", "info", "Lorry Receipt vehicle number does not match GRN vehicle number.",
                      {"lr_vehicle": lr_veh, "grn_vehicles": sorted(ctx.grn_vehicles)}, key=lr_veh)
            lr_inv = _docnum(lr.get("invoice_number"))
            if lr_inv and h.number and lr_inv != h.number:
                c.add("LR_INVOICE_REF_MISMATCH", "info", "Lorry Receipt references a different invoice number.",
                      {"lr_invoice": lr_inv, "invoice_number": h.number}, key=lr_inv)

    def _validate_packing_list(self, ctx: _Ctx) -> None:
        pls = ctx.docs.get("packing_list", [])
        if not pls:
            return
        quantities = [q for q in (_qty(pl.get("total_quantity")) for pl in pls) if q is not None]
        if not quantities:
            return
        pl_total = sum(quantities, ZERO)       # several packing lists = several consignments
        inv_total = sum((ln.qty for ln in ctx.lines if ln.qty is not None), ZERO)
        if inv_total > 0 and pl_total != inv_total:
            ctx.c.add("PACKING_LIST_QTY_MISMATCH", "info",
                      "Packing List total quantity does not match total Invoice line quantity.",
                      {"packing_list_qty": str(pl_total), "invoice_qty": str(inv_total)})

    def _validate_quality_certificates(self, ctx: _Ctx) -> None:
        c = ctx.c
        by_sku_batch: set[tuple[str | None, str | None]] = set()
        by_sku: dict[str, set[str | None]] = {}

        for coa in ctx.docs.get("quality_certificate", []):
            sku, batch = _sku(coa.get("item_code")), _batch(coa.get("batch_number"))
            by_sku_batch.add((sku, batch))
            if sku:
                by_sku.setdefault(sku, set()).add(batch)
            overall = str(coa.get("overall_result") or "").strip().upper()
            if overall in _FAILED_COA:
                c.add("COA_QUALITY_FAILED", "block",
                      f"Quality Certificate {coa.get('certificate_number')} failed inspection.",
                      {"certificate": coa.get("certificate_number"), "sku": sku, "batch": batch, "result": overall},
                      key=(coa.get("certificate_number"), sku, batch))

        for ln in ctx.lines:
            if not ln.sku or not (ctx.products.get(ln.sku) or {}).get("requires_coa"):
                continue
            if ln.batch:
                satisfied = (ln.sku, ln.batch) in by_sku_batch
            else:  # no batch on invoice: any COA for the SKU is acceptable
                satisfied = ln.sku in by_sku
            if not satisfied:
                other = sorted(b for b in by_sku.get(ln.sku, ()) if b)
                c.add("MISSING_REQUIRED_COA", "block",
                      f"Product {ln.sku} requires a Quality Certificate (COA) for batch {ln.batch}, but none was found."
                      if ln.batch else f"Product {ln.sku} requires a Quality Certificate (COA), but none was found.",
                      {"sku": ln.sku, "batch": ln.batch, "coa_batches_available": other},
                      key=(ln.sku, ln.batch))

    def _validate_credit_debit_notes(self, ctx: _Ctx) -> tuple[Decimal, Decimal]:
        """Returns (net adjustment to payable, total credit applied)."""
        c, h = ctx.c, ctx.hdr
        net = credit_total = ZERO
        seen: set[tuple[str, str]] = set()
        groups = (
            ("CREDIT", ctx.docs.get("credit_note", []), "credit_note_number", -1),
            ("DEBIT", ctx.docs.get("debit_note", []), "debit_note_number", 1),
        )
        for kind, notes, num_key, sign in groups:
            for n in notes:
                num = _docnum(n.get(num_key))
                if num:
                    if (kind, num) in seen:
                        c.add("DUPLICATE_NOTE_IN_PACK", "block",
                              f"{kind.title()} Note {num} appears more than once in the pack.",
                              {"note_number": num}, key=(kind, num))
                        continue
                    seen.add((kind, num))
                orig = _docnum(n.get("original_invoice_number"))
                if not orig:
                    c.add("NOTE_MISSING_INVOICE_REF", "info",
                          f"{kind.title()} Note {num} does not reference an original invoice; not applied.",
                          key=(kind, num))
                    continue
                if h.number and orig != h.number:
                    c.add(f"{kind}_NOTE_INVOICE_MISMATCH", "block",
                          f"{kind.title()} Note references a different original invoice.",
                          {f"{kind.lower()}_note_number": num, "orig_inv": orig, "invoice": h.number})
                    continue   # never adjust this invoice with another invoice's note
                amt = _amt(n.get("total_amount"))
                if amt is None or amt <= 0:
                    c.add("INVALID_NOTE_AMOUNT", "block",
                          f"{kind.title()} Note {num} has a missing or non-positive amount.",
                          {"note_number": num, "amount": None if amt is None else str(amt)})
                    continue
                net += sign * amt
                if kind == "CREDIT":
                    credit_total += amt

        if h.total is not None and credit_total > h.total:
            c.add("CREDIT_NOTE_EXCEEDS_INVOICE", "block", "Credit notes exceed the invoice total.",
                  {"credit_total": str(credit_total), "invoice_total": str(h.total)})
        return net, credit_total

    # ------------------------------------------------------------------ #
    # Line-level 3-way match
    # ------------------------------------------------------------------ #
    @staticmethod
    def _po_lines(pack: PackSnapshot) -> dict[str, tuple[Decimal, Decimal, str | None]]:
        out: dict[str, tuple[Decimal, Decimal, str | None]] = {}
        if pack.po and pack.po.lines:
            for raw_sku, p in pack.po.lines.items():
                if not isinstance(p, dict):
                    continue
                out[_sku(raw_sku) or raw_sku] = (
                    _qty(p.get("quantity")) or ZERO,
                    _amt(p.get("unit_price")) or ZERO,
                    _uom(p.get("unit")),
                )
        return out

    def _aggregate_grns(self, grns: list[Any]) -> dict[str, _GrnAgg]:
        agg: dict[str, _GrnAgg] = {}
        for grn in grns:
            for raw_sku, g in (getattr(grn, "lines", None) or {}).items():
                if not isinstance(g, dict):
                    continue
                entry = agg.setdefault(_sku(raw_sku) or raw_sku, _GrnAgg())
                accepted = _qty(g.get("accepted_qty"))      # `is None`, never `or`: 0 is a real value
                rejected = _qty(g.get("rejected_qty")) or ZERO
                if accepted is None:
                    received = _qty(g.get("quantity"))
                    # `quantity` is treated as gross received, so rejects are never paid for
                    accepted = max(ZERO, received - rejected) if received is not None else ZERO
                entry.accepted += max(ZERO, accepted)
                entry.rejected += max(ZERO, rejected)
                exp = _to_date(g.get("expiry_date"))
                if exp and (entry.earliest_expiry is None or exp < entry.earliest_expiry):
                    entry.earliest_expiry = exp
                b = _batch(g.get("batch_number"))
                if b:
                    entry.batches.add(b)
        return agg

    def _validate_lines_3way(self, ctx: _Ctx) -> tuple[list[dict[str, Any]], Decimal, Decimal]:
        c, pack, h = ctx.c, ctx.pack, ctx.hdr
        lines = ctx.lines
        if not lines:
            c.add("EMPTY_INVOICE_LINES", "block", "Tax Invoice contains no line items.")
            return [], ZERO, ZERO

        po_map = self._po_lines(pack)
        grn_agg = self._aggregate_grns(ctx.grns)
        price_tol, qty_tol = _dec(pack.price_tolerance_pct), _dec(pack.qty_tolerance_pct)
        min_shelf = pack.min_shelf_life_days
        approvable = bool(pack.po and ctx.grns)     # nothing is payable before PO + receipt exist

        # Remaining balances, so a SKU repeated on several invoice lines is never double-approved
        grn_left = {s: a.accepted for s, a in grn_agg.items()}
        po_left = {s: v[0] for s, v in po_map.items() if v[0] > 0}

        results: list[dict[str, Any]] = []
        total_payable = total_debit = sum_line_totals = ZERO
        seen_skus: set[str] = set()

        for ln in lines:
            sku = ln.sku
            qty = ln.qty if ln.qty is not None else ZERO

            # Header-level amounts for this line (also feeds the invoice-sum check)
            base_taxable = ln.taxable
            if base_taxable is None and ln.price is not None:
                base_taxable = _q(qty * ln.price - ln.discount)
            base_taxable = base_taxable if base_taxable is not None else ZERO
            if ln.tax_amt is not None:
                tax_amt = ln.tax_amt
            elif ln.rate is not None:
                tax_amt = _q(base_taxable * ln.rate / HUNDRED)
            else:
                tax_amt = ZERO
            billed_total = ln.total if ln.total is not None else base_taxable + tax_amt
            sum_line_totals += billed_total

            if not sku:
                c.add("MISSING_LINE_SKU", "block", f"Invoice line {ln.idx} is missing item_code/SKU.",
                      {"line_index": ln.idx, "description": ln.description}, key=ln.idx)
                debit = _q(max(ZERO, billed_total))
                total_debit += debit
                results.append(self._row(ln, None, "mismatch", ZERO, ZERO, ZERO, ZERO, ZERO, billed_total, ZERO, debit))
                continue

            if sku in seen_skus:
                c.add("DUPLICATE_SKU_ON_INVOICE", "info",
                      f"SKU {sku} appears on more than one invoice line; balances are allocated across lines.",
                      {"sku": sku}, key=sku)
            seen_skus.add(sku)

            status = "matched"
            prod = ctx.products.get(sku) or {}
            po_entry = po_map.get(sku)
            grn_line = grn_agg.get(sku)

            # --- Basic line sanity ---------------------------------------
            if ln.qty is None:
                c.add("MISSING_LINE_QTY", "block", f"SKU {sku}: quantity is missing or unreadable.",
                      {"sku": sku, "line_index": ln.idx}, key=(sku, ln.idx, "qty"))
                status = "mismatch"
            elif ln.qty < 0:
                c.add("NEGATIVE_LINE_QTY", "block", f"SKU {sku}: negative quantity on invoice line.",
                      {"sku": sku, "quantity": str(ln.qty)}, key=(sku, ln.idx, "negqty"))
                status = "mismatch"
            if ln.price is None:
                c.add("MISSING_LINE_PRICE", "block", f"SKU {sku}: unit price is missing and cannot be derived.",
                      {"sku": sku, "line_index": ln.idx}, key=(sku, ln.idx, "price"))
                status = "mismatch"
            elif ln.price < 0:
                c.add("NEGATIVE_LINE_PRICE", "block", f"SKU {sku}: negative unit price on invoice line.",
                      {"sku": sku, "unit_price": str(ln.price)}, key=(sku, ln.idx, "negprice"))
                status = "mismatch"
            if ln.rate is None:
                c.add("MISSING_LINE_TAX_RATE", "info", f"SKU {sku}: GST rate missing on invoice line.",
                      {"sku": sku}, key=(sku, "rate"))

            inv_price = ln.price if ln.price is not None else ZERO
            # With a line discount compare the net price, otherwise the declared price
            cmp_price = (ln.taxable / qty) if (ln.discount > 0 and ln.taxable is not None and qty > 0) else inv_price

            # --- A. Product master ---------------------------------------
            if prod:
                m_hsn = _hsn(prod.get("hsn_code"))
                if ln.hsn and m_hsn and not _hsn_compatible(ln.hsn, m_hsn):
                    c.add("HSN_MISMATCH", "block", f"SKU {sku} HSN ({ln.hsn}) does not match Product Master ({m_hsn}).",
                          {"sku": sku, "invoice_hsn": ln.hsn, "master_hsn": m_hsn}, key=(sku, ln.hsn))
                    status = "mismatch"
                m_rate = _rate(prod.get("gst_rate"))
                if ln.rate is not None and m_rate is not None and ln.rate != m_rate:
                    c.add("GST_RATE_MISMATCH", "block",
                          f"SKU {sku} GST rate ({ln.rate}%) differs from Product Master ({m_rate}%).",
                          {"sku": sku, "invoice_rate": str(ln.rate), "master_rate": str(m_rate)}, key=(sku, ln.rate))
                    status = "mismatch"

            # --- B. Line math --------------------------------------------
            if ln.price is not None and ln.taxable is not None and not ln.price_derived:
                expected_taxable = _q(qty * ln.price - ln.discount)
                if abs(expected_taxable - ln.taxable) > TOL:
                    c.add("LINE_TAXABLE_MATH_MISMATCH", "block",
                          f"SKU {sku}: quantity * unit_price - discount ({expected_taxable}) != taxable_value ({ln.taxable}).",
                          {"sku": sku, "computed": str(expected_taxable), "declared": str(ln.taxable)},
                          key=(sku, ln.idx, "taxable"))
                    status = "mismatch"
            if ln.total is not None and abs(base_taxable + tax_amt - ln.total) > TOL:
                c.add("LINE_TOTAL_MATH_MISMATCH", "block",
                      f"SKU {sku}: taxable_value + tax_amount ({base_taxable + tax_amt}) != total_amount ({ln.total}).",
                      {"sku": sku, "computed": str(base_taxable + tax_amt), "declared": str(ln.total)},
                      key=(sku, ln.idx, "total"))
                status = "mismatch"
            # Rate vs amount (skipped when cess is present: line tax may include it)
            if ln.rate is not None and ln.tax_amt is not None and h.cess == 0:
                expected_tax = _q(base_taxable * ln.rate / HUNDRED)
                if abs(expected_tax - ln.tax_amt) > TOL:
                    c.add("LINE_TAX_AMOUNT_MISMATCH", "block",
                          f"SKU {sku}: tax at {ln.rate}% on {base_taxable} is {expected_tax}, invoice shows {ln.tax_amt}.",
                          {"sku": sku, "expected_tax": str(expected_tax), "declared_tax": str(ln.tax_amt)},
                          key=(sku, ln.idx, "tax"))
                    status = "mismatch"

            # --- C. PO comparison ----------------------------------------
            po_price = ZERO
            po_qty = ZERO
            po_cap: Decimal | None = None
            if pack.po:
                if po_entry is None:
                    c.add("UNORDERED_ITEM", "block",
                          f"SKU {sku} is billed on Invoice but not present on PO {pack.po.po_number}.",
                          {"sku": sku, "po_number": pack.po.po_number}, key=sku)
                    status = "mismatch"
                else:
                    po_qty, po_price, po_uom = po_entry
                    if ln.uom and po_uom and ln.uom != po_uom:
                        c.add("UOM_MISMATCH", "block", f"SKU {sku} UOM mismatch: Invoice ({ln.uom}) vs PO ({po_uom}).",
                              {"sku": sku, "invoice_uom": ln.uom, "po_uom": po_uom}, key=(sku, ln.uom))
                        status = "mismatch"
                    if po_price > 0:
                        diff_pct = (cmp_price - po_price) / po_price * HUNDRED
                        if diff_pct > price_tol:
                            c.add("PRICE_VARIANCE_EXCEEDED", "block",
                                  f"SKU {sku} unit price ({cmp_price}) exceeds PO price ({po_price}) by {diff_pct:.2f}%.",
                                  {"sku": sku, "invoice_price": str(cmp_price), "po_price": str(po_price),
                                   "variance_pct": f"{diff_pct:.2f}", "tolerance_pct": str(price_tol)},
                                  key=(sku, ln.idx, "price"))
                            status = "mismatch"
                        elif diff_pct < 0:
                            c.add("FAVORABLE_PRICE_VARIANCE", "info",
                                  f"SKU {sku} billed lower ({cmp_price}) than PO price ({po_price}).",
                                  {"sku": sku, "invoice_price": str(cmp_price), "po_price": str(po_price)},
                                  key=(sku, ln.idx, "fav"))
                    if po_qty > 0:
                        po_cap = po_left.get(sku, ZERO)
                        over = qty - po_cap
                        if over > 0:
                            over_pct = over / po_cap * HUNDRED if po_cap > 0 else None
                            if over_pct is None or over_pct > qty_tol:
                                c.add("QTY_EXCEEDS_PO", "block",
                                      f"SKU {sku} billed qty ({qty}) exceeds remaining PO qty ({po_cap}).",
                                      {"sku": sku, "invoice_qty": str(qty), "po_remaining_qty": str(po_cap),
                                       "po_qty": str(po_qty), "tolerance_pct": str(qty_tol)},
                                      key=(sku, ln.idx, "poqty"))
                                status = "mismatch"

            # --- D. GRN comparison ---------------------------------------
            grn_avail = ZERO
            grn_rejected = ZERO
            if ctx.grns:
                if grn_line is None:
                    c.add("ITEM_NOT_RECEIVED_IN_GRN", "block",
                          f"SKU {sku} was billed on Invoice but has zero receipt across all GRNs.",
                          {"sku": sku, "billed_qty": str(qty)}, key=(sku, ln.idx))
                    status = "mismatch"
                else:
                    grn_avail = grn_left.get(sku, ZERO)
                    grn_rejected = grn_line.rejected
                    if grn_rejected > 0:
                        c.add("GRN_QUANTITY_REJECTED", "info",
                              f"SKU {sku} had {grn_rejected} units rejected at GRN inspection.",
                              {"sku": sku, "rejected_qty": str(grn_rejected), "accepted_qty": str(grn_line.accepted)},
                              key=sku)
                    if grn_avail > 0:
                        over_pct = (qty - grn_avail) / grn_avail * HUNDRED
                        if over_pct > qty_tol:
                            c.add("QTY_OVERBILLED_VS_GRN", "block",
                                  f"SKU {sku} billed qty ({qty}) exceeds GRN accepted qty ({grn_avail}) by {over_pct:.2f}%.",
                                  {"sku": sku, "invoice_qty": str(qty), "grn_accepted_qty": str(grn_avail),
                                   "variance_pct": f"{over_pct:.2f}", "tolerance_pct": str(qty_tol)},
                                  key=(sku, ln.idx, "grnqty"))
                            status = "mismatch"
                    elif qty > 0:
                        c.add("ZERO_ACCEPTED_QTY", "block",
                              f"SKU {sku} has 0 accepted units available on GRN but {qty} units billed.",
                              {"sku": sku, "invoice_qty": str(qty)}, key=(sku, ln.idx, "zero"))
                        status = "mismatch"

                    if po_qty > 0 and grn_line.accepted > po_qty * (ONE + qty_tol / HUNDRED):
                        c.add("OVER_RECEIPT_VS_PO", "info",
                              f"SKU {sku} accepted on GRN ({grn_line.accepted}) exceeds PO qty ({po_qty}).",
                              {"sku": sku}, key=sku)

                    if min_shelf is not None and grn_line.earliest_expiry:
                        remaining = (grn_line.earliest_expiry - self.today).days
                        if remaining < min_shelf:
                            c.add("INSUFFICIENT_SHELF_LIFE", "block",
                                  f"SKU {sku} remaining shelf life ({remaining} days) is below minimum ({min_shelf} days).",
                                  {"sku": sku, "expiry_date": grn_line.earliest_expiry.isoformat(),
                                   "remaining_days": remaining}, key=sku)
                            status = "mismatch"

                    if ln.batch and grn_line.batches and ln.batch not in grn_line.batches:
                        c.add("BATCH_MISMATCH_INVOICE_GRN", "info",
                              f"SKU {sku} invoice batch {ln.batch} was not received on any GRN.",
                              {"sku": sku, "invoice_batch": ln.batch, "grn_batches": sorted(grn_line.batches)},
                              key=(sku, ln.batch))

            # --- E. Approved payable vs suggested debit note --------------
            approved_qty = ZERO
            approved_total = ZERO
            if approvable and not (pack.po and po_entry is None):
                approved_qty = max(ZERO, min(qty, grn_avail))
                if po_cap is not None:
                    approved_qty = min(approved_qty, po_cap)
                eff_price = min(cmp_price, po_price) if po_price > 0 else cmp_price
                eff_price = max(ZERO, eff_price)
                if approved_qty == qty and eff_price == cmp_price:
                    ratio = ONE                          # nothing to cut: pay exactly what was billed
                else:
                    billed_taxable = ln.taxable if ln.taxable is not None else base_taxable
                    ratio = min(ONE, (approved_qty * eff_price) / billed_taxable) if billed_taxable > 0 else ZERO
                approved_total = _q(billed_total * ratio)
                if sku in grn_left:
                    grn_left[sku] = max(ZERO, grn_left[sku] - approved_qty)
                if sku in po_left:
                    po_left[sku] = max(ZERO, po_left[sku] - approved_qty)

            billed_total_q = _q(billed_total)
            if approvable:
                debit = max(ZERO, billed_total_q - approved_total)
            else:
                debit = ZERO                              # pending: nothing to claw back yet
                if status == "matched":
                    status = "pending"
            total_payable += approved_total
            total_debit += debit

            results.append(self._row(ln, sku, status, po_qty, grn_avail, grn_rejected, qty, po_price,
                                     billed_total_q, approved_total, debit, inv_price))

        # --- F. Sum of lines vs header total -----------------------------
        if h.total is not None:
            allowed = max(TOL, CENT * len(lines))
            if abs(sum_line_totals + h.round_off - h.total) > allowed:
                c.add("LINE_SUM_VS_HEADER_MISMATCH", "block",
                      "Sum of invoice line totals does not match invoice header total_amount.",
                      {"lines_sum": str(sum_line_totals), "header_total": str(h.total)})

        # --- G. PO items absent from this invoice (partial fulfilment) ---
        for po_sku, (pq, _, _) in po_map.items():
            if po_sku not in seen_skus:
                c.add("PARTIAL_PO_INVOICED", "info",
                      f"PO SKU {po_sku} was not included on this invoice (partial fulfillment).",
                      {"sku": po_sku, "po_qty": str(pq)}, key=po_sku)

        return results, _q(total_payable), _q(total_debit)

    @staticmethod
    def _row(ln: _Line, sku: str | None, status: str, po_qty: Decimal, grn_accepted: Decimal,
             grn_rejected: Decimal, inv_qty: Decimal, po_price: Decimal, billed: Decimal,
             approved: Decimal, debit: Decimal, inv_price: Decimal = ZERO) -> dict[str, Any]:
        return {
            "line_index": ln.idx,
            "sku": sku,
            "description": ln.description,
            "status": status,
            "po_qty": str(po_qty),
            "grn_accepted_qty": str(grn_accepted),
            "grn_rejected_qty": str(grn_rejected),
            "invoice_qty": str(inv_qty),
            "po_price": str(po_price),
            "invoice_price": str(inv_price),
            "billed_total": str(billed),
            "approved_payable": str(approved),
            "debit_note_suggested": str(debit),
        }

    # ------------------------------------------------------------------ #
    # Routing decision
    # ------------------------------------------------------------------ #
    @staticmethod
    def _build_result(
        c: _Collector,
        invoice_total: Decimal,
        payable_amount: Decimal,
        debit_note_amount: Decimal,
        lines: list[dict[str, Any]],
        checked_docs: list[str],
    ) -> MatchResult:
        blocking = c.blocking
        route: Route
        if not blocking:
            route, ok = "auto_approve", True
        elif blocking <= {"MISSING_GRN"}:
            route, ok = "wait", False                 # only waiting on warehouse receipt
        elif blocking & _INVESTIGATE_CODES:
            route, ok = "investigate", False          # compliance / fraud / quality signals
        else:
            route, ok = "human_review", False         # ordinary operational variances

        return MatchResult(
            ok=ok, route=route, issues=c.items, invoice_total=invoice_total,
            payable_amount=payable_amount, debit_note_amount=debit_note_amount,
            lines=lines, checked_documents=checked_docs,
        )