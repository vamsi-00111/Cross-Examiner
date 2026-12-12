
from decimal import Decimal
from typing import Any

from schemas.schemas import DocumentType
from schemas.snapshots import Issue

from rules.normalize import (
    clean_text,
    normalize_amount,
    normalize_date,
    normalize_document_number,
    normalize_gst_rate,
    normalize_gstin,
    normalize_hsn,
    normalize_identifier,
    normalize_quantity,
    normalize_sku,
    normalize_uom,
    normalize_vehicle_number,
)


# =========================================================
# SHARED HELPERS
# =========================================================

def _add_issue(
    issues: list[Issue],
    code: str,
    message: str,
    severity: str = "block",
    **evidence: Any,
) -> None:
    issues.append(
        Issue(
            code=code,
            severity=severity,
            message=message,
            evidence=evidence,
        )
    )


def _validate_base_fields(
    content: dict[str, Any],
    doc_label: str,
    issues: list[Issue],
) -> None:
    """Validates common DocumentBase fields."""

    sup_gstin_raw = content.get("supplier_gstin")

    if sup_gstin_raw and not normalize_gstin(sup_gstin_raw):
        _add_issue(
            issues,
            "INVALID_SUPPLIER_GSTIN",
            f"{doc_label}: Invalid supplier GSTIN format.",
            doc_type=doc_label,
            supplier_gstin=sup_gstin_raw,
        )

    buy_gstin_raw = content.get("buyer_gstin")

    if buy_gstin_raw and not normalize_gstin(buy_gstin_raw):
        _add_issue(
            issues,
            "INVALID_BUYER_GSTIN",
            f"{doc_label}: Invalid buyer GSTIN format.",
            doc_type=doc_label,
            buyer_gstin=buy_gstin_raw,
        )

    doc_date_raw = content.get("document_date")

    if doc_date_raw and not normalize_date(doc_date_raw):
        _add_issue(
            issues,
            "INVALID_DOCUMENT_DATE",
            f"{doc_label}: Unparseable document_date.",
            doc_type=doc_label,
            document_date=doc_date_raw,
        )


def _validate_lines(
    lines: Any,
    doc_label: str,
    issues: list[Issue],
    require_prices: bool = True,
) -> Decimal:
    """Validates line items and returns the sum of line total_amounts."""

    if not isinstance(lines, list) or len(lines) == 0:
        _add_issue(
            issues,
            "MISSING_LINE_ITEMS",
            f"{doc_label}: Document has no line items.",
            doc_type=doc_label,
        )
        return Decimal("0.00")

    sum_totals = Decimal("0.00")

    for idx, line in enumerate(lines, start=1):

        if not isinstance(line, dict):
            _add_issue(
                issues,
                "INVALID_LINE_OBJECT",
                f"{doc_label}: Line {idx} is not a valid dictionary.",
                doc_type=doc_label,
                line_index=idx,
            )
            continue

        sku = normalize_sku(line.get("item_code"))
        desc = clean_text(line.get("description"))

        if not sku and not desc:
            _add_issue(
                issues,
                "MISSING_LINE_ITEM_IDENTIFIER",
                f"{doc_label}: Line {idx} missing both item_code and description.",
                doc_type=doc_label,
                line_index=idx,
            )

        hsn_raw = line.get("hsn_code")

        if hsn_raw and not normalize_hsn(hsn_raw):
            _add_issue(
                issues,
                "INVALID_LINE_HSN",
                f"{doc_label}: Line {idx} has invalid HSN code.",
                doc_type=doc_label,
                line_index=idx,
                sku=sku,
                hsn_code=hsn_raw,
            )

        qty = normalize_quantity(line.get("quantity"))

        if qty is None or qty <= Decimal("0"):
            _add_issue(
                issues,
                "INVALID_OR_MISSING_QUANTITY",
                f"{doc_label}: Line {idx} quantity is missing or <= 0.",
                doc_type=doc_label,
                line_index=idx,
                sku=sku,
                quantity=line.get("quantity"),
            )

        if line.get("unit") and not normalize_uom(line.get("unit")):
            _add_issue(
                issues,
                "INVALID_LINE_UOM",
                f"{doc_label}: Line {idx} has unrecognized unit of measure.",
                doc_type=doc_label,
                line_index=idx,
                unit=line.get("unit"),
            )

        if require_prices:

            unit_price = normalize_amount(line.get("unit_price"))

            if unit_price is None or unit_price < Decimal("0"):
                _add_issue(
                    issues,
                    "INVALID_OR_MISSING_UNIT_PRICE",
                    f"{doc_label}: Line {idx} unit_price is missing or negative.",
                    doc_type=doc_label,
                    line_index=idx,
                    sku=sku,
                    unit_price=line.get("unit_price"),
                )

            tax_rate_raw = line.get("tax_rate")

            if (
                tax_rate_raw is not None
                and normalize_gst_rate(tax_rate_raw) is None
            ):
                _add_issue(
                    issues,
                    "INVALID_GST_RATE",
                    f"{doc_label}: Line {idx} has non-standard GST rate.",
                    severity="info",
                    doc_type=doc_label,
                    line_index=idx,
                    tax_rate=tax_rate_raw,
                )

            taxable = normalize_amount(line.get("taxable_value"))

            tax_amt = (
                normalize_amount(line.get("tax_amount"))
                or Decimal("0.00")
            )

            line_total = normalize_amount(line.get("total_amount"))

            if qty is not None and unit_price is not None and taxable is not None:

                expected_taxable = (
                    qty * unit_price
                ).quantize(Decimal("0.01"))

                if abs(expected_taxable - taxable) > Decimal("1.00"):
                    _add_issue(
                        issues,
                        "LINE_TAXABLE_MATH_ERROR",
                        f"{doc_label}: Line {idx} qty * unit_price != taxable_value.",
                        doc_type=doc_label,
                        line_index=idx,
                        expected=str(expected_taxable),
                        actual=str(taxable),
                    )

            if taxable is not None and line_total is not None:

                if abs((taxable + tax_amt) - line_total) > Decimal("1.00"):
                    _add_issue(
                        issues,
                        "LINE_TOTAL_MATH_ERROR",
                        f"{doc_label}: Line {idx} taxable_value + tax_amount != total_amount.",
                        doc_type=doc_label,
                        line_index=idx,
                        expected=str(taxable + tax_amt),
                        actual=str(line_total),
                    )

            if line_total is not None:
                sum_totals += line_total

    return sum_totals


def _validate_tax_details(
    tax_details: Any,
    doc_label: str,
    issues: list[Issue],
) -> Decimal:
    """Validates TaxDetails and returns total tax."""

    if not isinstance(tax_details, dict):
        return Decimal("0.00")

    cgst = normalize_amount(tax_details.get("cgst")) or Decimal("0.00")
    sgst = normalize_amount(tax_details.get("sgst")) or Decimal("0.00")
    igst = normalize_amount(tax_details.get("igst")) or Decimal("0.00")
    cess = normalize_amount(tax_details.get("cess")) or Decimal("0.00")

    declared_total = normalize_amount(tax_details.get("total_tax"))

    if igst > 0 and (cgst > 0 or sgst > 0):
        _add_issue(
            issues,
            "MIXED_IGST_AND_CGST_SGST",
            f"{doc_label}: Cannot charge both IGST and CGST/SGST.",
            doc_type=doc_label,
            cgst=str(cgst),
            sgst=str(sgst),
            igst=str(igst),
        )

    computed_tax = cgst + sgst + igst + cess

    if (
        declared_total is not None
        and abs(computed_tax - declared_total) > Decimal("1.00")
    ):
        _add_issue(
            issues,
            "TAX_BREAKDOWN_MISMATCH",
            f"{doc_label}: Tax components sum ({computed_tax}) != total_tax ({declared_total}).",
            doc_type=doc_label,
            computed=str(computed_tax),
            declared=str(declared_total),
        )

    return declared_total if declared_total is not None else computed_tax


# =========================================================
# 1. PURCHASE ORDER VALIDATOR
# =========================================================

def validate_purchase_order(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.PURCHASE_ORDER.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("po_number")):
        _add_issue(issues, "MISSING_PO_NUMBER", "Purchase Order is missing po_number.", doc_type=label)

    if not normalize_gstin(content.get("supplier_gstin")):
        _add_issue(issues, "MISSING_PO_SUPPLIER_GSTIN", "Purchase Order is missing valid supplier_gstin.", doc_type=label)

    po_date = normalize_date(content.get("po_date") or content.get("document_date"))

    if not po_date:
        _add_issue(issues, "MISSING_PO_DATE", "Purchase Order is missing valid po_date.", doc_type=label)

    delivery_date = normalize_date(content.get("delivery_date"))

    if po_date and delivery_date and delivery_date < po_date:
        _add_issue(
            issues,
            "INVALID_PO_DELIVERY_DATE",
            "Purchase Order delivery_date cannot be earlier than po_date.",
            doc_type=label,
            po_date=po_date,
            delivery_date=delivery_date,
        )

    _validate_lines(content.get("lines"), label, issues, require_prices=True)
    _validate_tax_details(content.get("tax_details"), label, issues)

    total_amount = normalize_amount(content.get("total_amount"))

    if total_amount is None or total_amount <= Decimal("0"):
        _add_issue(issues, "INVALID_PO_TOTAL_AMOUNT", "Purchase Order total_amount is missing or <= 0.", doc_type=label)


# =========================================================
# 2. LORRY RECEIPT VALIDATOR
# =========================================================

def validate_lorry_receipt(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.LORRY_RECEIPT.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("lr_number")):
        _add_issue(issues, "MISSING_LR_NUMBER", "Lorry Receipt is missing lr_number.", doc_type=label)

    if not normalize_date(content.get("lr_date") or content.get("document_date")):
        _add_issue(issues, "MISSING_LR_DATE", "Lorry Receipt is missing valid lr_date.", severity="info", doc_type=label)

    veh_raw = content.get("vehicle_number")

    if not veh_raw:
        _add_issue(issues, "MISSING_LR_VEHICLE_NUMBER", "Lorry Receipt is missing vehicle_number.", doc_type=label)

    elif not normalize_vehicle_number(veh_raw):
        _add_issue(
            issues,
            "INVALID_LR_VEHICLE_NUMBER",
            "Lorry Receipt vehicle_number does not match valid registration format.",
            doc_type=label,
            vehicle_number=veh_raw,
        )

    if not clean_text(content.get("transporter_name")):
        _add_issue(issues, "MISSING_TRANSPORTER_NAME", "Lorry Receipt is missing transporter_name.", severity="info", doc_type=label)

    if not clean_text(content.get("origin")) or not clean_text(content.get("destination")):
        _add_issue(issues, "MISSING_LR_ROUTE", "Lorry Receipt is missing origin or destination.", severity="info", doc_type=label)

    if (
        not normalize_document_number(content.get("po_number"))
        and not normalize_document_number(content.get("invoice_number"))
    ):
        _add_issue(
            issues,
            "UNLINKED_LORRY_RECEIPT",
            "Lorry Receipt has neither po_number nor invoice_number reference.",
            doc_type=label,
        )


# =========================================================
# 3. PACKING LIST VALIDATOR
# =========================================================

def validate_packing_list(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.PACKING_LIST.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("packing_list_number")):
        _add_issue(issues, "MISSING_PACKING_LIST_NUMBER", "Packing List is missing packing_list_number.", doc_type=label)

    if not normalize_date(content.get("packing_date") or content.get("document_date")):
        _add_issue(issues, "MISSING_PACKING_DATE", "Packing List is missing valid packing_date.", severity="info", doc_type=label)

    lines = content.get("lines") or []

    _validate_lines(lines, label, issues, require_prices=False)

    net_wt = normalize_quantity(content.get("net_weight"))
    gross_wt = normalize_quantity(content.get("gross_weight"))

    if net_wt is not None and gross_wt is not None and gross_wt < net_wt:
        _add_issue(
            issues,
            "INVALID_PACKING_WEIGHTS",
            "Packing List gross_weight cannot be less than net_weight.",
            doc_type=label,
            gross_weight=str(gross_wt),
            net_weight=str(net_wt),
        )

    declared_total_qty = normalize_quantity(content.get("total_quantity"))

    if declared_total_qty is not None and isinstance(lines, list) and lines:
        sum_qty = sum(
            (
                normalize_quantity(line.get("quantity")) or Decimal("0")
                for line in lines
                if isinstance(line, dict)
            )
        )

        if sum_qty > 0 and declared_total_qty != sum_qty:
            _add_issue(
                issues,
                "PACKING_LIST_QTY_SUM_MISMATCH",
                "Packing List total_quantity does not match sum of line quantities.",
                doc_type=label,
                declared=str(declared_total_qty),
                computed=str(sum_qty),
            )


# =========================================================
# 4. TAX INVOICE VALIDATOR
# =========================================================

def validate_tax_invoice(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.TAX_INVOICE.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("invoice_number")):
        _add_issue(issues, "MISSING_INVOICE_NUMBER", "Tax Invoice is missing invoice_number.", doc_type=label)

    inv_date = normalize_date(content.get("invoice_date") or content.get("document_date"))

    if not inv_date:
        _add_issue(issues, "MISSING_INVOICE_DATE", "Tax Invoice is missing valid invoice_date.", doc_type=label)

    due_date = normalize_date(content.get("due_date"))

    if inv_date and due_date and due_date < inv_date:
        _add_issue(
            issues,
            "INVALID_INVOICE_DUE_DATE",
            "Tax Invoice due_date cannot precede invoice_date.",
            severity="info",
            doc_type=label,
            invoice_date=inv_date,
            due_date=due_date,
        )

    if not normalize_gstin(content.get("supplier_gstin")):
        _add_issue(issues, "MISSING_INVOICE_SUPPLIER_GSTIN", "Tax Invoice is missing valid supplier_gstin.", doc_type=label)

    if not normalize_gstin(content.get("buyer_gstin")):
        _add_issue(issues, "MISSING_INVOICE_BUYER_GSTIN", "Tax Invoice is missing valid buyer_gstin.", doc_type=label)

    if not normalize_document_number(content.get("po_number")):
        _add_issue(issues, "MISSING_INVOICE_PO_REF", "Tax Invoice is missing po_number reference.", doc_type=label)

    _validate_lines(content.get("lines"), label, issues, require_prices=True)

    header_tax = _validate_tax_details(content.get("tax_details"), label, issues)

    subtotal = normalize_amount(content.get("subtotal"))
    round_off = normalize_amount(content.get("round_off")) or Decimal("0.00")
    total_amount = normalize_amount(content.get("total_amount"))

    if total_amount is None or total_amount <= Decimal("0"):
        _add_issue(issues, "INVALID_INVOICE_TOTAL_AMOUNT", "Tax Invoice total_amount is missing or <= 0.", doc_type=label)

    elif subtotal is not None:
        expected_total = subtotal + header_tax + round_off

        if abs(expected_total - total_amount) > Decimal("1.00"):
            _add_issue(
                issues,
                "INVOICE_TOTAL_MATH_ERROR",
                "Tax Invoice subtotal + tax + round_off != total_amount.",
                doc_type=label,
                expected=str(expected_total),
                actual=str(total_amount),
            )


# =========================================================
# 5. QUALITY CERTIFICATE VALIDATOR
# =========================================================

def validate_quality_certificate(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.QUALITY_CERTIFICATE.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("certificate_number")):
        _add_issue(issues, "MISSING_COA_CERTIFICATE_NUMBER", "Quality Certificate is missing certificate_number.", doc_type=label)

    if not normalize_date(content.get("certificate_date") or content.get("document_date")):
        _add_issue(issues, "MISSING_COA_DATE", "Quality Certificate is missing valid certificate_date.", severity="info", doc_type=label)

    if not normalize_sku(content.get("item_code")) and not clean_text(content.get("product_name")):
        _add_issue(issues, "MISSING_COA_PRODUCT", "Quality Certificate is missing item_code and product_name.", doc_type=label)

    if not normalize_identifier(content.get("batch_number")):
        _add_issue(issues, "MISSING_COA_BATCH_NUMBER", "Quality Certificate is missing batch_number.", doc_type=label)

    tests = content.get("test_results")

    if not isinstance(tests, list) or len(tests) == 0:
        _add_issue(issues, "MISSING_COA_TEST_RESULTS", "Quality Certificate contains no test_results.", doc_type=label)

    else:
        for idx, test in enumerate(tests, start=1):

            if not isinstance(test, dict) or not clean_text(test.get("test_name")):
                _add_issue(
                    issues,
                    "INVALID_COA_TEST_ENTRY",
                    f"Quality Certificate test {idx} is missing test_name.",
                    doc_type=label,
                    test_index=idx,
                )
                continue

            t_res = (clean_text(test.get("result")) or "").upper()

            if t_res in {"FAIL", "FAILED", "REJECT", "OOS", "NOT OK"}:
                _add_issue(
                    issues,
                    "COA_INDIVIDUAL_TEST_FAILED",
                    f"Quality Certificate test '{test.get('test_name')}' failed.",
                    doc_type=label,
                    test_name=test.get("test_name"),
                    observed=test.get("observed_value"),
                    specification=test.get("specification"),
                )

    overall = (clean_text(content.get("overall_result")) or "").upper()

    if not overall:
        _add_issue(issues, "MISSING_COA_OVERALL_RESULT", "Quality Certificate is missing overall_result.", doc_type=label)

    elif overall in {"FAIL", "FAILED", "REJECT", "REJECTED", "OOS"}:
        _add_issue(
            issues,
            "COA_OVERALL_FAILED",
            "Quality Certificate overall_result indicates failure.",
            doc_type=label,
            overall_result=overall,
        )


# =========================================================
# 6. CREDIT NOTE VALIDATOR
# =========================================================

def validate_credit_note(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.CREDIT_NOTE.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("credit_note_number")):
        _add_issue(issues, "MISSING_CREDIT_NOTE_NUMBER", "Credit Note is missing credit_note_number.", doc_type=label)

    if not normalize_date(content.get("credit_note_date") or content.get("document_date")):
        _add_issue(issues, "MISSING_CREDIT_NOTE_DATE", "Credit Note is missing valid credit_note_date.", doc_type=label)

    if not normalize_document_number(content.get("original_invoice_number")):
        _add_issue(issues, "MISSING_CN_ORIGINAL_INVOICE", "Credit Note is missing original_invoice_number.", doc_type=label)

    if not clean_text(content.get("reason")):
        _add_issue(issues, "MISSING_CREDIT_NOTE_REASON", "Credit Note is missing reason.", severity="info", doc_type=label)

    if content.get("lines"):
        _validate_lines(content.get("lines"), label, issues, require_prices=True)

    _validate_tax_details(content.get("tax_details"), label, issues)

    total_amount = normalize_amount(content.get("total_amount"))

    if total_amount is None or total_amount <= Decimal("0"):
        _add_issue(issues, "INVALID_CREDIT_NOTE_AMOUNT", "Credit Note total_amount is missing or <= 0.", doc_type=label)


# =========================================================
# 7. DEBIT NOTE VALIDATOR
# =========================================================

def validate_debit_note(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.DEBIT_NOTE.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("debit_note_number")):
        _add_issue(issues, "MISSING_DEBIT_NOTE_NUMBER", "Debit Note is missing debit_note_number.", doc_type=label)

    if not normalize_date(content.get("debit_note_date") or content.get("document_date")):
        _add_issue(issues, "MISSING_DEBIT_NOTE_DATE", "Debit Note is missing valid debit_note_date.", doc_type=label)

    if not normalize_document_number(content.get("original_invoice_number")):
        _add_issue(issues, "MISSING_DN_ORIGINAL_INVOICE", "Debit Note is missing original_invoice_number.", doc_type=label)

    if not clean_text(content.get("reason")):
        _add_issue(issues, "MISSING_DEBIT_NOTE_REASON", "Debit Note is missing reason.", severity="info", doc_type=label)

    if content.get("lines"):
        _validate_lines(content.get("lines"), label, issues, require_prices=True)

    _validate_tax_details(content.get("tax_details"), label, issues)

    total_amount = normalize_amount(content.get("total_amount"))

    if total_amount is None or total_amount <= Decimal("0"):
        _add_issue(issues, "INVALID_DEBIT_NOTE_AMOUNT", "Debit Note total_amount is missing or <= 0.", doc_type=label)


# =========================================================
# 8. GOODS RECEIPT NOTE VALIDATOR
# =========================================================

def validate_goods_receipt_note(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.GOODS_RECEIPT_NOTE.value

    _validate_base_fields(content, label, issues)

    if not normalize_document_number(content.get("grn_number")):
        _add_issue(issues, "MISSING_GRN_NUMBER", "GRN is missing grn_number.", doc_type=label)

    if not normalize_date(content.get("grn_date") or content.get("document_date")):
        _add_issue(issues, "MISSING_GRN_DATE", "GRN is missing valid grn_date.", doc_type=label)

    if not normalize_document_number(content.get("po_number")):
        _add_issue(issues, "MISSING_GRN_PO_REF", "GRN is missing po_number reference.", doc_type=label)

    veh_raw = content.get("vehicle_number")

    if veh_raw and not normalize_vehicle_number(veh_raw):
        _add_issue(
            issues,
            "INVALID_GRN_VEHICLE_NUMBER",
            "GRN vehicle_number format is invalid.",
            severity="info",
            doc_type=label,
            vehicle_number=veh_raw,
        )

    _validate_lines(content.get("lines"), label, issues, require_prices=False)

    acc_qty = normalize_quantity(content.get("accepted_quantity"))
    rej_qty = normalize_quantity(content.get("rejected_quantity"))

    if acc_qty is not None and acc_qty < Decimal("0"):
        _add_issue(issues, "NEGATIVE_GRN_ACCEPTED_QTY", "GRN accepted_quantity cannot be negative.", doc_type=label)

    if rej_qty is not None and rej_qty < Decimal("0"):
        _add_issue(issues, "NEGATIVE_GRN_REJECTED_QTY", "GRN rejected_quantity cannot be negative.", doc_type=label)


# =========================================================
# 9. E-WAY BILL VALIDATOR
# =========================================================

def validate_eway_bill(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.EWAY_BILL.value

    _validate_base_fields(content, label, issues)

    ewb_num = normalize_document_number(content.get("eway_bill_number"))

    if not ewb_num or not ewb_num.isdigit() or len(ewb_num) != 12:
        _add_issue(
            issues,
            "INVALID_EWAY_BILL_NUMBER",
            "E-Way Bill number must be a valid 12-digit numeric identifier.",
            doc_type=label,
            eway_bill_number=content.get("eway_bill_number"),
        )

    gen_date = normalize_date(content.get("generated_date") or content.get("document_date"))
    valid_until = normalize_date(content.get("valid_until"))

    if not gen_date:
        _add_issue(issues, "MISSING_EWAY_GENERATED_DATE", "E-Way Bill is missing valid generated_date.", doc_type=label)

    if not valid_until:
        _add_issue(issues, "MISSING_EWAY_VALID_UNTIL", "E-Way Bill is missing valid_until date.", doc_type=label)

    if gen_date and valid_until and valid_until < gen_date:
        _add_issue(
            issues,
            "INVALID_EWAY_VALIDITY_RANGE",
            "E-Way Bill valid_until cannot be earlier than generated_date.",
            doc_type=label,
            generated_date=gen_date,
            valid_until=valid_until,
        )

    if not normalize_document_number(content.get("invoice_number")):
        _add_issue(issues, "MISSING_EWAY_INVOICE_REF", "E-Way Bill is missing invoice_number.", doc_type=label)

    veh_raw = content.get("vehicle_number")

    if veh_raw and not normalize_vehicle_number(veh_raw):
        _add_issue(
            issues,
            "INVALID_EWAY_VEHICLE_NUMBER",
            "E-Way Bill vehicle_number format is invalid.",
            doc_type=label,
            vehicle_number=veh_raw,
        )

    total_val = normalize_amount(content.get("total_value"))

    if total_val is None or total_val <= Decimal("0"):
        _add_issue(issues, "INVALID_EWAY_TOTAL_VALUE", "E-Way Bill total_value is missing or <= 0.", doc_type=label)


# =========================================================
# 10. E-INVOICE VALIDATOR
# =========================================================

def validate_e_invoice(content: dict[str, Any], issues: list[Issue]) -> None:

    label = DocumentType.E_INVOICE.value

    _validate_base_fields(content, label, issues)

    irn = normalize_identifier(content.get("irn"))

    if not irn or len(irn) != 64:
        _add_issue(
            issues,
            "INVALID_EINVOICE_IRN",
            "E-Invoice IRN is missing or not a valid 64-character hash.",
            doc_type=label,
            irn=content.get("irn"),
        )

    if not normalize_document_number(content.get("invoice_number")):
        _add_issue(issues, "MISSING_EINVOICE_NUMBER", "E-Invoice is missing invoice_number.", doc_type=label)

    seller_gstin = content.get("seller_gstin") or content.get("supplier_gstin")

    if not normalize_gstin(seller_gstin):
        _add_issue(issues, "INVALID_EINVOICE_SELLER_GSTIN", "E-Invoice seller_gstin is missing or invalid.", doc_type=label)

    if not normalize_gstin(content.get("buyer_gstin")):
        _add_issue(issues, "INVALID_EINVOICE_BUYER_GSTIN", "E-Invoice buyer_gstin is missing or invalid.", doc_type=label)

    if not clean_text(content.get("signed_qr_code")):
        _add_issue(issues, "MISSING_EINVOICE_QR_CODE", "E-Invoice is missing signed_qr_code.", severity="info", doc_type=label)

    _validate_lines(content.get("lines"), label, issues, require_prices=True)

    header_tax = _validate_tax_details(content.get("tax_details"), label, issues)

    taxable_val = normalize_amount(content.get("taxable_value"))
    total_inv_val = normalize_amount(content.get("total_invoice_value"))

    if total_inv_val is None or total_inv_val <= Decimal("0"):
        _add_issue(issues, "INVALID_EINVOICE_TOTAL_VALUE", "E-Invoice total_invoice_value is missing or <= 0.", doc_type=label)

    elif taxable_val is not None:
        expected_total = taxable_val + header_tax

        if abs(expected_total - total_inv_val) > Decimal("1.00"):
            _add_issue(
                issues,
                "EINVOICE_TOTAL_MATH_ERROR",
                "E-Invoice taxable_value + tax != total_invoice_value.",
                doc_type=label,
                expected=str(expected_total),
                actual=str(total_inv_val),
            )


# =========================================================
# VALIDATOR MAP
# =========================================================

VALIDATOR_MAP = {
    DocumentType.PURCHASE_ORDER: validate_purchase_order,
    DocumentType.LORRY_RECEIPT: validate_lorry_receipt,
    DocumentType.PACKING_LIST: validate_packing_list,
    DocumentType.TAX_INVOICE: validate_tax_invoice,
    DocumentType.QUALITY_CERTIFICATE: validate_quality_certificate,
    DocumentType.CREDIT_NOTE: validate_credit_note,
    DocumentType.DEBIT_NOTE: validate_debit_note,
    DocumentType.GOODS_RECEIPT_NOTE: validate_goods_receipt_note,
    DocumentType.EWAY_BILL: validate_eway_bill,
    DocumentType.E_INVOICE: validate_e_invoice,
}


# =========================================================
# DISPATCHER
# =========================================================

def validate_document(
    doc_type: DocumentType,
    content: dict[str, Any],
    issues: list[Issue],
) -> None:
    """
    Validates a document by receiving its type and content separately.
    """

    if not isinstance(content, dict):
        _add_issue(
            issues,
            "INVALID_DOCUMENT_PAYLOAD",
            "Document content must be a dictionary.",
            doc_type=str(doc_type),
        )
        return

    # Accept either DocumentType enum or its string value.
    if isinstance(doc_type, str):
        try:
            doc_type = DocumentType(doc_type)
        except ValueError:
            _add_issue(
                issues,
                "UNKNOWN_DOCUMENT_TYPE",
                f"Unsupported document type: '{doc_type}'.",
                doc_type=doc_type,
            )
            return

    validator = VALIDATOR_MAP.get(doc_type)

    if validator is None:
        _add_issue(
            issues,
            "UNKNOWN_DOCUMENT_TYPE",
            f"Unsupported document type: '{doc_type}'.",
            doc_type=str(doc_type),
        )
        return

    validator(content, issues)


# =========================================================
# VALIDATE ALL DOCUMENTS
# =========================================================

def validate_all_documents(
    documents: list[dict[str, Any]],
    issues: list[Issue],
) -> None:
    """
    Supports flat extracted documents:

    {
        "doc_type": "eway_bill",
        "eway_bill_number": "...",
        "invoice_number": "..."
    }

    Also supports nested documents:

    {
        "doc_type": "eway_bill",
        "content": {
            "eway_bill_number": "...",
            "invoice_number": "..."
        }
    }
    """

    if not isinstance(documents, list):
        _add_issue(
            issues,
            "INVALID_DOCUMENTS_PAYLOAD",
            "Documents must be provided as a list.",
        )
        return

    for document in documents:

        if not isinstance(document, dict):
            _add_issue(
                issues,
                "INVALID_DOCUMENT_PAYLOAD",
                "Document entry is not a valid dictionary.",
            )
            continue

        doc_type = document.get("doc_type")

        if "content" in document:
            content = document["content"]
        else:
            # Backward compatibility with your flat extraction output.
            content = {
                key: value
                for key, value in document.items()
                if key != "doc_type"
            }

        validate_document(
            doc_type=doc_type,
            content=content,
            issues=issues,
        )


# =========================================================
# TESTING
# =========================================================

if __name__ == "__main__":

    from ingestion.reader import extract_file_content

    test_file_path = "demo-data/files/0003_ewaybill.json"


    data = extract_file_content(test_file_path)
    print(data)

    print("+"*50)

    issues_list: list[Issue] = []
    doc_label = data.structured_output["document_type"]
    data=data.structured_output


    validate_document(doc_label,data, issues_list)

    for issue in issues_list:
        print(issue)
