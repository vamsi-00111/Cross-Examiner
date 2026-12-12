"""Tests for match_engine.MatchEngine.

Run:  pytest test.py -v      (or: python test.py)

The pack/PO/GRN objects are built with SimpleNamespace, so the tests only depend on the
attribute names the engine reads, not on the constructors of your real schema classes.
Issue/MatchResult still come from your real `schemas.snapshots`.

If your real `normalize_gstin` validates the GSTIN checksum, replace the GSTIN
constants below with valid ones (keep SUP/BUY same-state and BUY_OTHER different-state).
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from rules.match_engine import MatchEngine

TODAY = date(2026, 12, 12)
SUP = "27AAPFU0939F1ZV"        # supplier, Maharashtra (state 27)
BUY = "27AABCU9603R1ZX"        # buyer, same state  -> CGST + SGST
BUY_OTHER = "29AABCU9603R1ZJ"  # buyer, other state -> IGST
IRN = "a" * 64


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #
def money(x) -> str:
    return f"{Decimal(str(x)):.2f}"


def line(sku="A", qty=10, price=100, rate=18, **extra):
    taxable = Decimal(str(qty)) * Decimal(str(price))
    tax = taxable * Decimal(rate) / 100
    d = {
        "item_code": sku, "quantity": str(qty), "unit_price": money(price),
        "taxable_value": money(taxable), "tax_rate": str(rate), "tax_amount": money(tax),
        "total_amount": money(taxable + tax), "hsn_code": "1234", "unit": "KG",
        "description": f"Item {sku}",
    }
    d.update(extra)
    return d


def invoice(lines=None, interstate=False, **over):
    lines = [line()] if lines is None else lines
    subtotal = sum((Decimal(l["taxable_value"]) for l in lines
                    if isinstance(l, dict) and l.get("taxable_value") is not None), Decimal("0"))
    tax = sum((Decimal(l["tax_amount"]) for l in lines
               if isinstance(l, dict) and l.get("tax_amount") is not None), Decimal("0"))
    td = ({"igst": money(tax), "total_tax": money(tax)} if interstate
          else {"cgst": money(tax / 2), "sgst": money(tax / 2), "total_tax": money(tax)})
    d = {
        "document_type": "tax_invoice", "invoice_number": "INV-1", "invoice_date": "2026-12-01",
        "po_number": "PO-1", "supplier_gstin": SUP, "buyer_gstin": BUY_OTHER if interstate else BUY,
        "subtotal": money(subtotal), "round_off": "0.00", "tax_details": td,
        "total_amount": money(subtotal + tax), "lines": lines,
    }
    d.update(over)
    return d


def po(lines=None, **over):
    lines = lines or {"A": {"quantity": "10", "unit_price": "100", "unit": "KG"}}
    d = dict(po_number="PO-1", supplier_gstin=SUP, buyer_gstin=BUY, po_date="2026-11-20", lines=lines)
    d.update(over)
    return NS(**d)


def grn(number="GRN-1", lines=None, date_="2026-12-02", vehicle=None):
    lines = lines or {"A": {"accepted_qty": "10"}}
    return NS(grn_number=number, received_date=date_, vehicle_no=vehicle, lines=lines)


def pack(documents=None, po_=..., grns=None, products=None, **over):
    d = dict(
        documents=[invoice()] if documents is None else documents,
        po=po() if po_ is ... else po_,
        grns=[grn()] if grns is None else grns,
        products=products if products is not None else {"A": {"hsn_code": "1234", "gst_rate": "18"}},
        duplicate_hits=[], confidence_threshold=0.8, eway_value_tolerance_pct=2,
        price_tolerance_pct=2, qty_tolerance_pct=2, min_shelf_life_days=90,
    )
    d.update(over)
    return NS(**d)


def run(**kw):
    return MatchEngine(TODAY).evaluate(pack(**kw))


def blocks(r):
    return {i.code for i in r.issues if i.severity == "block"}


def infos(r):
    return {i.code for i in r.issues if i.severity == "info"}


def row(r, idx=0):
    return r.lines[idx]


# --------------------------------------------------------------------------- #
# Happy path & routing
# --------------------------------------------------------------------------- #
def test_clean_pack_auto_approves():
    r = run()
    assert r.ok and r.route == "auto_approve"
    assert blocks(r) == set()
    assert r.invoice_total == Decimal("1180.00")
    assert r.payable_amount == Decimal("1180.00")
    assert r.debit_note_amount == Decimal("0.00")
    assert row(r)["status"] == "matched"


def test_checked_documents_listed():
    r = run()
    assert r.checked_documents == ["tax_invoice:INV-1"]


def test_missing_grn_waits():
    r = run(grns=[])
    assert r.route == "wait" and blocks(r) == {"MISSING_GRN"}
    assert r.payable_amount == 0          # nothing payable before receipt
    assert r.debit_note_amount == 0       # and nothing to claw back yet
    assert row(r)["status"] == "pending"


def test_missing_po_goes_to_review_and_pays_nothing():
    r = run(po_=None)
    assert r.route == "human_review" and "MISSING_PO" in blocks(r)
    assert r.payable_amount == 0


def test_missing_grn_and_po_is_not_wait():
    r = run(po_=None, grns=[])
    assert r.route == "human_review"      # wait only when GRN is the *only* blocker


def test_missing_invoice():
    r = run(documents=[])
    assert blocks(r) == {"MISSING_INVOICE"} and r.payable_amount == 0 and r.lines == []


def test_multiple_invoices_blocked():
    r = run(documents=[invoice(), invoice(invoice_number="INV-2")])
    assert "MULTIPLE_INVOICES_IN_PACK" in blocks(r)


def test_duplicate_hits_investigate():
    r = run(duplicate_hits=[{"invoice": "INV-1"}])
    assert r.route == "investigate" and "DUPLICATE_DOCUMENT_DETECTED" in blocks(r)


def test_malformed_document_does_not_crash():
    r = run(documents=[invoice(), "oops", None])
    assert "MALFORMED_DOCUMENT" in blocks(r)


def test_doc_type_aliases_and_case():
    inv = invoice(document_type="  Invoice ")
    r = run(documents=[inv])
    assert r.route == "auto_approve"


# --------------------------------------------------------------------------- #
# OCR confidence
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("conf", [0, 0.5, "0.3"])
def test_low_confidence_blocks(conf):
    r = run(documents=[invoice(confidence=conf)])
    assert "LOW_OCR_CONFIDENCE" in blocks(r)


def test_zero_confidence_not_ignored():
    # original code: `0 or extraction_confidence` -> None -> silently skipped
    r = run(documents=[invoice(confidence=0, extraction_confidence=0.99)])
    assert "LOW_OCR_CONFIDENCE" in blocks(r)


def test_confidence_percent_scale():
    assert "LOW_OCR_CONFIDENCE" not in blocks(run(documents=[invoice(confidence=95)]))
    assert "LOW_OCR_CONFIDENCE" in blocks(run(documents=[invoice(confidence=40)]))


def test_non_numeric_confidence_blocks_instead_of_crashing():
    r = run(documents=[invoice(confidence="high")])
    assert "INVALID_CONFIDENCE_VALUE" in blocks(r)


def test_confidence_at_threshold_passes():
    assert "LOW_OCR_CONFIDENCE" not in blocks(run(documents=[invoice(confidence=0.8)]))


# --------------------------------------------------------------------------- #
# Header cross-references
# --------------------------------------------------------------------------- #
def test_po_number_mismatch():
    r = run(documents=[invoice(po_number="PO-999")])
    assert "PO_NUMBER_MISMATCH" in blocks(r)


def test_invoice_without_po_reference_is_info_only():
    r = run(documents=[invoice(po_number=None)])
    assert "INVOICE_PO_REF_MISSING" in infos(r) and r.route == "auto_approve"


def test_supplier_gstin_mismatch_vs_po_investigates():
    r = run(po_=po(supplier_gstin="27AAACR5055K1Z7"))
    assert r.route == "investigate" and "SUPPLIER_GSTIN_MISMATCH" in blocks(r)


def test_buyer_gstin_mismatch_vs_po_investigates():
    r = run(po_=po(buyer_gstin="27AAACR5055K1Z7"))
    assert r.route == "investigate" and "BUYER_GSTIN_MISMATCH" in blocks(r)


def test_invalid_gstin_format():
    r = run(documents=[invoice(supplier_gstin="NOT-A-GSTIN")])
    assert "INVALID_GSTIN_FORMAT" in blocks(r)


def test_future_invoice_date():
    r = run(documents=[invoice(invoice_date="2027-01-01")])
    assert "INVOICE_DATE_IN_FUTURE" in blocks(r)


def test_invoice_before_po_date():
    r = run(documents=[invoice(invoice_date="2026-11-01")])
    assert "INVOICE_BEFORE_PO_DATE" in blocks(r)


def test_missing_header_fields():
    r = run(documents=[invoice(invoice_number=None, invoice_date=None, total_amount=None)])
    assert {"MISSING_INVOICE_NUMBER", "MISSING_INVOICE_DATE", "MISSING_INVOICE_TOTAL"} <= blocks(r)


def test_non_positive_total():
    r = run(documents=[invoice(total_amount="0")])
    assert "NON_POSITIVE_INVOICE_TOTAL" in blocks(r)


def test_grn_before_invoice_is_info_only():
    r = run(grns=[grn(date_="2026-11-25")])
    assert "GRN_BEFORE_INVOICE_DATE" in infos(r) and r.route == "auto_approve"


def test_grn_dated_in_future_info():
    assert "GRN_DATE_IN_FUTURE" in infos(run(grns=[grn(date_="2027-02-01")]))


# --------------------------------------------------------------------------- #
# Header math & GST
# --------------------------------------------------------------------------- #
def test_interstate_invoice_with_igst_is_valid():
    r = run(documents=[invoice(interstate=True)], po_=po(buyer_gstin=BUY_OTHER))
    assert r.route == "auto_approve", [i.code for i in r.issues]


def test_igst_with_cgst_sgst_invalid_combination():
    inv = invoice()
    inv["tax_details"]["igst"] = "180.00"
    assert "INVALID_GST_COMBINATION" in blocks(run(documents=[inv]))


def test_same_state_charging_igst():
    inv = invoice(interstate=True)
    inv["buyer_gstin"] = BUY            # same state as supplier
    assert "GST_STATE_TYPE_MISMATCH" in blocks(run(documents=[inv]))


def test_interstate_charging_cgst_sgst():
    inv = invoice()
    inv["buyer_gstin"] = BUY_OTHER
    assert "GST_STATE_TYPE_MISMATCH" in blocks(run(documents=[inv], po_=po(buyer_gstin=BUY_OTHER)))


def test_cgst_sgst_unequal():
    inv = invoice()
    inv["tax_details"].update(cgst="100.00", sgst="80.00")
    assert "CGST_SGST_UNEQUAL" in blocks(run(documents=[inv]))


def test_negative_tax():
    inv = invoice()
    inv["tax_details"]["cess"] = "-5"
    assert "NEGATIVE_TAX_AMOUNT" in blocks(run(documents=[inv]))


def test_tax_component_sum_mismatch():
    inv = invoice()
    inv["tax_details"]["total_tax"] = "500.00"
    assert "TAX_COMPONENT_SUM_MISMATCH" in blocks(run(documents=[inv]))


def test_header_total_mismatch():
    r = run(documents=[invoice(total_amount="1500.00")])
    assert "INVOICE_HEADER_TOTAL_MISMATCH" in blocks(r)


def test_rounding_within_tolerance_passes():
    r = run(documents=[invoice(total_amount="1180.40")])
    assert "INVOICE_HEADER_TOTAL_MISMATCH" not in blocks(r)


def test_round_off_is_applied():
    inv = invoice(total_amount="1180.50", round_off="0.50")
    assert "INVOICE_HEADER_TOTAL_MISMATCH" not in blocks(run(documents=[inv]))


# --------------------------------------------------------------------------- #
# Line-level 3-way match
# --------------------------------------------------------------------------- #
def test_zero_accepted_qty_is_not_treated_as_full_acceptance():
    g = grn(lines={"A": {"accepted_qty": 0, "quantity": 10, "rejected_qty": 10}})
    r = run(grns=[g])
    assert "ZERO_ACCEPTED_QTY" in blocks(r)
    assert r.payable_amount == 0 and r.debit_note_amount == Decimal("1180.00")


def test_short_receipt_pays_only_accepted_and_suggests_debit():
    r = run(grns=[grn(lines={"A": {"accepted_qty": 6}})])
    assert "QTY_OVERBILLED_VS_GRN" in blocks(r)
    assert r.payable_amount == Decimal("708.00")
    assert r.debit_note_amount == Decimal("472.00")
    assert row(r)["status"] == "mismatch"


def test_quantity_fallback_subtracts_rejects():
    g = grn(lines={"A": {"quantity": 10, "rejected_qty": 4}})
    r = run(grns=[g])
    assert row(r)["grn_accepted_qty"] == "6" and r.payable_amount == Decimal("708.00")


def test_qty_within_tolerance_not_blocked_but_payable_capped():
    # billed 10 vs accepted 9.9 = 1.01% over (< 2%)
    r = run(grns=[grn(lines={"A": {"accepted_qty": "9.9"}})])
    assert "QTY_OVERBILLED_VS_GRN" not in blocks(r)
    assert r.payable_amount < Decimal("1180.00")


def test_grn_rejections_are_info_and_do_not_block():
    r = run(grns=[grn(lines={"A": {"accepted_qty": 10, "rejected_qty": 2}})])
    assert "GRN_QUANTITY_REJECTED" in infos(r) and r.route == "auto_approve"


def test_multiple_grns_are_aggregated():
    r = run(grns=[grn("G1", {"A": {"accepted_qty": 4}}), grn("G2", {"A": {"accepted_qty": 6}})])
    assert r.route == "auto_approve" and r.payable_amount == Decimal("1180.00")


def test_duplicate_grn_not_double_counted():
    g = grn("G1", {"A": {"accepted_qty": 6}})
    r = run(grns=[g, g])
    assert "DUPLICATE_GRN_IN_PACK" in blocks(r)
    assert row(r)["grn_accepted_qty"] == "6"


def test_same_sku_on_two_lines_not_double_approved():
    r = run(documents=[invoice([line(), line()])])
    assert "DUPLICATE_SKU_ON_INVOICE" in infos(r)
    assert {"QTY_EXCEEDS_PO", "ZERO_ACCEPTED_QTY"} <= blocks(r)
    assert r.payable_amount == Decimal("1180.00")          # only 10 units were ever receivable
    assert r.debit_note_amount == Decimal("1180.00")


def test_price_above_po_blocks_and_caps_payable():
    r = run(documents=[invoice([line(price=110)])])
    assert "PRICE_VARIANCE_EXCEEDED" in blocks(r)
    assert r.payable_amount == Decimal("1180.00") and r.debit_note_amount == Decimal("118.00")


def test_price_within_tolerance_ok():
    r = run(documents=[invoice([line(price="101")])])
    assert "PRICE_VARIANCE_EXCEEDED" not in blocks(r)


def test_favorable_price_is_info():
    r = run(documents=[invoice([line(price=90)])])
    assert "FAVORABLE_PRICE_VARIANCE" in infos(r) and r.route == "auto_approve"
    assert r.payable_amount == Decimal("1062.00")          # pay the lower billed price


def test_unordered_item_not_payable():
    r = run(
        documents=[invoice([line(), line("B", 1, 50)])],
        grns=[grn(lines={"A": {"accepted_qty": 10}, "B": {"accepted_qty": 1}})],
    )
    assert "UNORDERED_ITEM" in blocks(r)
    assert r.payable_amount == Decimal("1180.00") and r.debit_note_amount == Decimal("59.00")


def test_item_not_received():
    r = run(documents=[invoice([line(), line("B", 1, 50)])],
            po_=po({"A": {"quantity": 10, "unit_price": 100, "unit": "KG"},
                    "B": {"quantity": 1, "unit_price": 50, "unit": "KG"}}))
    assert "ITEM_NOT_RECEIVED_IN_GRN" in blocks(r)


def test_qty_exceeds_po():
    r = run(documents=[invoice([line(qty=20)])],
            grns=[grn(lines={"A": {"accepted_qty": 20}})])
    assert "QTY_EXCEEDS_PO" in blocks(r)
    assert r.payable_amount == Decimal("1180.00")          # capped at PO qty 10


def test_over_receipt_vs_po_info():
    r = run(grns=[grn(lines={"A": {"accepted_qty": 15}})])
    assert "OVER_RECEIPT_VS_PO" in infos(r)


def test_uom_mismatch():
    r = run(documents=[invoice([line(unit="BOX")])])
    assert "UOM_MISMATCH" in blocks(r)


def test_partial_po_invoice_is_info():
    r = run(po_=po({"A": {"quantity": 10, "unit_price": 100, "unit": "KG"},
                    "B": {"quantity": 5, "unit_price": 10, "unit": "KG"}}))
    assert "PARTIAL_PO_INVOICED" in infos(r) and r.route == "auto_approve"


def test_hsn_prefix_is_compatible():
    assert "HSN_MISMATCH" not in blocks(run(documents=[invoice([line(hsn_code="12345678")])]))


def test_hsn_mismatch():
    assert "HSN_MISMATCH" in blocks(run(documents=[invoice([line(hsn_code="9999")])]))


def test_gst_rate_mismatch_vs_master():
    r = run(documents=[invoice([line(rate=12)])])
    assert "GST_RATE_MISMATCH" in blocks(r)


def test_line_taxable_math_mismatch():
    r = run(documents=[invoice([line(taxable_value="5000.00")])])
    assert "LINE_TAXABLE_MATH_MISMATCH" in blocks(r)


def test_line_total_math_mismatch():
    r = run(documents=[invoice([line(total_amount="9999.00")])])
    assert "LINE_TOTAL_MATH_MISMATCH" in blocks(r)


def test_line_tax_amount_vs_rate_mismatch():
    r = run(documents=[invoice([line(tax_amount="50.00", total_amount="1050.00")])])
    assert "LINE_TAX_AMOUNT_MISMATCH" in blocks(r)


def test_line_discount_supported():
    l = line(discount_amount="100.00", taxable_value="900.00", tax_amount="162.00", total_amount="1062.00")
    r = run(documents=[invoice([l])])
    assert "LINE_TAXABLE_MATH_MISMATCH" not in blocks(r)


def test_line_sum_vs_header_mismatch():
    r = run(documents=[invoice([line()], total_amount="1180.00", subtotal="1000.00",
                               tax_details={"cgst": "90", "sgst": "90", "total_tax": "180"})]
            )
    assert "LINE_SUM_VS_HEADER_MISMATCH" not in blocks(r)
    inv = invoice([line(), line("A", 1, 100)])
    inv["total_amount"] = "1180.00"
    inv["subtotal"] = "1000.00"
    assert "LINE_SUM_VS_HEADER_MISMATCH" in blocks(run(documents=[inv]))


def test_missing_sku_line_kept_in_totals():
    r = run(documents=[invoice([line(), line(item_code=None)])])
    assert "MISSING_LINE_SKU" in blocks(r)
    assert "LINE_SUM_VS_HEADER_MISMATCH" not in blocks(r)      # original dropped the line -> false alarm
    assert len(r.lines) == 2 and r.lines[1]["sku"] is None
    assert r.debit_note_amount == Decimal("1180.00")


def test_empty_lines():
    r = run(documents=[invoice([])])
    assert "EMPTY_INVOICE_LINES" in blocks(r)


def test_negative_qty_and_price():
    r = run(documents=[invoice([line(qty=-1)])])
    assert "NEGATIVE_LINE_QTY" in blocks(r)
    r = run(documents=[invoice([line(price=-5)])])
    assert "NEGATIVE_LINE_PRICE" in blocks(r)


def test_missing_qty_and_price():
    l = line()
    l["quantity"] = None
    assert "MISSING_LINE_QTY" in blocks(run(documents=[invoice([l])]))
    l = line()
    l["unit_price"] = None
    l["taxable_value"] = None
    assert "MISSING_LINE_PRICE" in blocks(run(documents=[invoice([l])]))


def test_unit_price_derived_from_taxable():
    l = line()
    l["unit_price"] = None
    r = run(documents=[invoice([l])])
    assert "MISSING_LINE_PRICE" not in blocks(r) and r.payable_amount == Decimal("1180.00")


def test_malformed_invoice_line():
    inv = invoice()
    inv["lines"].append("garbage")
    assert "MALFORMED_INVOICE_LINE" in blocks(run(documents=[inv]))


def test_shelf_life_below_minimum():
    g = grn(lines={"A": {"accepted_qty": 10, "expiry_date": "2027-01-01"}})
    assert "INSUFFICIENT_SHELF_LIFE" in blocks(run(grns=[g]))


def test_expired_stock():
    g = grn(lines={"A": {"accepted_qty": 10, "expiry_date": "2026-12-01"}})
    assert "INSUFFICIENT_SHELF_LIFE" in blocks(run(grns=[g]))


def test_shelf_life_ok():
    g = grn(lines={"A": {"accepted_qty": 10, "expiry_date": "2027-12-01"}})
    assert "INSUFFICIENT_SHELF_LIFE" not in blocks(run(grns=[g]))


def test_shelf_life_unparseable_date_does_not_crash():
    g = grn(lines={"A": {"accepted_qty": 10, "expiry_date": "not a date"}})
    assert run(grns=[g]).route == "auto_approve"


def test_batch_mismatch_invoice_vs_grn_is_info():
    r = run(documents=[invoice([line(batch_number="B1")])],
            grns=[grn(lines={"A": {"accepted_qty": 10, "batch_number": "B2"}})])
    assert "BATCH_MISMATCH_INVOICE_GRN" in infos(r)


def test_tolerances_as_none_do_not_crash():
    r = run(price_tolerance_pct=None, qty_tolerance_pct=None, eway_value_tolerance_pct=None,
            min_shelf_life_days=None)
    assert r.route == "auto_approve"


def test_sku_normalization_across_documents():
    r = run(documents=[invoice([line(sku=" a ")])])
    assert r.route == "auto_approve"


# --------------------------------------------------------------------------- #
# E-invoice
# --------------------------------------------------------------------------- #
def einv(**over):
    d = {"document_type": "e_invoice", "irn": IRN, "invoice_number": "INV-1",
         "total_invoice_value": "1180.00", "seller_gstin": SUP, "buyer_gstin": BUY}
    d.update(over)
    return d


def test_valid_einvoice_passes():
    assert run(documents=[invoice(), einv()]).route == "auto_approve"


@pytest.mark.parametrize("irn", [None, "", "abc", "z" * 64, "a" * 63])
def test_invalid_irn_investigates(irn):
    r = run(documents=[invoice(), einv(irn=irn)])
    assert r.route == "investigate" and "INVALID_IRN_FORMAT" in blocks(r)


def test_einvoice_value_mismatch_investigates():
    r = run(documents=[invoice(), einv(total_invoice_value="2000.00")])
    assert r.route == "investigate" and "EINVOICE_VALUE_MISMATCH" in blocks(r)


def test_einvoice_number_mismatch_investigates():
    r = run(documents=[invoice(), einv(invoice_number="INV-9")])
    assert r.route == "investigate" and "EINVOICE_NUMBER_MISMATCH" in blocks(r)


def test_einvoice_gstin_mismatches_investigate():
    assert run(documents=[invoice(), einv(seller_gstin="27AAACR5055K1Z7")]).route == "investigate"
    assert run(documents=[invoice(), einv(buyer_gstin="27AAACR5055K1Z7")]).route == "investigate"


def test_irn_on_invoice_must_match_einvoice():
    r = run(documents=[invoice(irn="b" * 64), einv()])
    assert "EINVOICE_IRN_MISMATCH" in blocks(r)


def test_multiple_einvoices_picks_matching_number():
    other = einv(invoice_number="INV-X", total_invoice_value="1.00")
    r = run(documents=[invoice(), other, einv()])
    assert "MULTIPLE_EINVOICES_ATTACHED" in infos(r) and r.route == "auto_approve"


# --------------------------------------------------------------------------- #
# E-way bill, LR, packing list
# --------------------------------------------------------------------------- #
def big_pack(**over):
    l = line(qty=500)
    docs = over.pop("extra", [])
    return run(documents=[invoice([l])] + docs,
               po_=po({"A": {"quantity": 500, "unit_price": 100, "unit": "KG"}}),
               grns=[grn(lines={"A": {"accepted_qty": 500}})], **over)


def test_missing_eway_over_threshold_is_info():
    r = big_pack()
    assert "MISSING_EWAY_BILL" in infos(r) and r.route == "auto_approve"


def test_no_eway_needed_below_threshold():
    assert "MISSING_EWAY_BILL" not in infos(run())


def test_eway_value_mismatch_blocks():
    ewb = {"document_type": "eway_bill", "eway_bill_number": "123456789012", "total_value": "1000"}
    assert "EWAY_BILL_VALUE_MISMATCH" in blocks(big_pack(extra=[ewb]))


def test_eway_value_within_tolerance():
    ewb = {"document_type": "eway_bill", "eway_bill_number": "123456789012", "total_value": "59000"}
    assert "EWAY_BILL_VALUE_MISMATCH" not in blocks(big_pack(extra=[ewb]))


def test_eway_number_mismatch_with_invoice_reference():
    ewb = {"document_type": "eway_bill", "eway_bill_number": "123456789012", "total_value": "1180"}
    inv = invoice(eway_bill_number="999999999999")
    assert "EWAY_BILL_NUMBER_MISMATCH" in blocks(run(documents=[inv, ewb]))


def test_eway_bad_format_info_only():
    ewb = {"document_type": "eway_bill", "eway_bill_number": "12AB", "total_value": "1180"}
    assert "INVALID_EWAY_BILL_FORMAT" in infos(run(documents=[invoice(), ewb]))


def test_eway_vehicle_mismatch_and_expiry_are_info_only():
    ewb = {"document_type": "eway_bill", "eway_bill_number": "123456789012", "total_value": "1180",
           "vehicle_number": "MH12AB1234", "valid_until": "2026-12-01"}
    r = run(documents=[invoice(), ewb], grns=[grn(vehicle="KA01XY9999", date_="2026-12-05")])
    assert {"VEHICLE_NUMBER_MISMATCH", "EWAY_BILL_EXPIRED_BEFORE_RECEIPT"} <= infos(r)
    assert r.route == "auto_approve"


def test_lorry_receipt_mismatches_are_info():
    lr = {"document_type": "lorry_receipt", "vehicle_number": "KA01XY9999", "invoice_number": "INV-9"}
    r = run(documents=[invoice(), lr], grns=[grn(vehicle="MH12AB1234")])
    assert {"LR_GRN_VEHICLE_MISMATCH", "LR_INVOICE_REF_MISMATCH"} <= infos(r)
    assert r.route == "auto_approve"


def test_packing_list_mismatch_info_and_multiple_lists_summed():
    pl = {"document_type": "packing_list", "total_quantity": "7"}
    assert "PACKING_LIST_QTY_MISMATCH" in infos(run(documents=[invoice(), pl]))
    pls = [{"document_type": "packing_list", "total_quantity": "4"},
           {"document_type": "packing_list", "total_quantity": "6"}]
    assert "PACKING_LIST_QTY_MISMATCH" not in infos(run(documents=[invoice()] + pls))


# --------------------------------------------------------------------------- #
# Quality certificates
# --------------------------------------------------------------------------- #
COA_PRODUCTS = {"A": {"hsn_code": "1234", "gst_rate": "18", "requires_coa": True}}


def coa(batch="B1", result="PASS", number="C-1"):
    return {"document_type": "quality_certificate", "item_code": "A", "batch_number": batch,
            "overall_result": result, "certificate_number": number}


def test_required_coa_missing():
    r = run(products=COA_PRODUCTS)
    assert "MISSING_REQUIRED_COA" in blocks(r) and r.route == "human_review"


def test_required_coa_present_with_matching_batch():
    r = run(documents=[invoice([line(batch_number="B1")]), coa("B1")], products=COA_PRODUCTS)
    assert r.route == "auto_approve"


def test_coa_for_other_batch_does_not_satisfy():
    r = run(documents=[invoice([line(batch_number="B1")]), coa("B2")], products=COA_PRODUCTS)
    assert "MISSING_REQUIRED_COA" in blocks(r)


def test_coa_without_invoice_batch_accepts_any_batch():
    r = run(documents=[invoice(), coa("B9")], products=COA_PRODUCTS)
    assert "MISSING_REQUIRED_COA" not in blocks(r)


@pytest.mark.parametrize("result", ["fail", "FAILED", "Rejected", "oos"])
def test_failed_coa_investigates(result):
    r = run(documents=[invoice(), coa(result=result)])
    assert r.route == "investigate" and "COA_QUALITY_FAILED" in blocks(r)


def test_non_string_coa_result_does_not_crash():
    assert run(documents=[invoice(), coa(result=None)]).route == "auto_approve"


# --------------------------------------------------------------------------- #
# Credit / debit notes
# --------------------------------------------------------------------------- #
def cn(amount="100", orig="INV-1", number="CN-1"):
    return {"document_type": "credit_note", "credit_note_number": number,
            "original_invoice_number": orig, "total_amount": amount}


def dn(amount="50", orig="INV-1", number="DN-1"):
    return {"document_type": "debit_note", "debit_note_number": number,
            "original_invoice_number": orig, "total_amount": amount}


def test_credit_note_reduces_payable():
    r = run(documents=[invoice(), cn("100")])
    assert r.payable_amount == Decimal("1080.00") and r.route == "auto_approve"


def test_debit_note_increases_payable():
    assert run(documents=[invoice(), dn("50")]).payable_amount == Decimal("1230.00")


def test_credit_exceeding_payable_blocks_and_floors_at_zero():
    r = run(documents=[invoice(), cn("5000")])
    assert {"CREDIT_NOTE_EXCEEDS_INVOICE", "NOTE_ADJUSTMENT_EXCEEDS_PAYABLE"} <= blocks(r)
    assert r.payable_amount == 0


def test_note_for_other_invoice_blocks_and_is_not_applied():
    r = run(documents=[invoice(), cn("100", orig="INV-9")])
    assert "CREDIT_NOTE_INVOICE_MISMATCH" in blocks(r)
    assert r.payable_amount == Decimal("1180.00")
    r = run(documents=[invoice(), dn("50", orig="INV-9")])
    assert "DEBIT_NOTE_INVOICE_MISMATCH" in blocks(r)


def test_note_without_invoice_reference_is_info_and_not_applied():
    r = run(documents=[invoice(), cn(orig=None)])
    assert "NOTE_MISSING_INVOICE_REF" in infos(r) and r.payable_amount == Decimal("1180.00")


@pytest.mark.parametrize("amount", [None, "0", "-100"])
def test_invalid_note_amount(amount):
    r = run(documents=[invoice(), cn(amount)])
    assert "INVALID_NOTE_AMOUNT" in blocks(r) and r.payable_amount == Decimal("1180.00")


def test_duplicate_note_not_applied_twice():
    r = run(documents=[invoice(), cn("100"), cn("100")])
    assert "DUPLICATE_NOTE_IN_PACK" in blocks(r) and r.payable_amount == Decimal("1080.00")


def test_possible_double_adjustment_flag():
    r = run(documents=[invoice(), cn("100")], grns=[grn(lines={"A": {"accepted_qty": 6}})])
    assert "POSSIBLE_DOUBLE_ADJUSTMENT" in infos(r)


# --------------------------------------------------------------------------- #
# Invariants
# --------------------------------------------------------------------------- #
def test_auto_approve_iff_no_blocking_issue():
    for kw in ({}, {"grns": []}, {"po_": None}, {"duplicate_hits": ["x"]}):
        r = run(**kw)
        assert r.ok == (r.route == "auto_approve") == (not blocks(r))


def test_payable_never_negative_and_money_has_two_decimals():
    r = run(documents=[invoice(), cn("99999")])
    assert r.payable_amount >= 0
    assert r.payable_amount == r.payable_amount.quantize(Decimal("0.01"))
    assert r.debit_note_amount == r.debit_note_amount.quantize(Decimal("0.01"))


def test_engine_is_deterministic():
    assert [i.code for i in run().issues] == [i.code for i in run().issues]


def test_reference_date_controls_shelf_life():
    g = grn(lines={"A": {"accepted_qty": 10, "expiry_date": "2027-03-15"}})
    early = MatchEngine(date(2026, 12, 12)).evaluate(pack(grns=[g]))     # ~93 days left
    late = MatchEngine(date(2027, 1, 12)).evaluate(pack(grns=[g]))       # ~62 days left
    assert "INSUFFICIENT_SHELF_LIFE" not in blocks(early)
    assert "INSUFFICIENT_SHELF_LIFE" in blocks(late)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))