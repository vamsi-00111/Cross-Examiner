
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# =========================================================
# COMMON ENUMS
# =========================================================

class DocumentType(str, Enum):
    PURCHASE_ORDER = "purchase_order"
    LORRY_RECEIPT = "lorry_receipt"
    PACKING_LIST = "packing_list"
    TAX_INVOICE = "tax_invoice"
    QUALITY_CERTIFICATE = "quality_certificate"
    CREDIT_NOTE = "credit_note"
    DEBIT_NOTE = "debit_note"
    GOODS_RECEIPT_NOTE = "goods_receipt_note"
    EWAY_BILL = "eway_bill"
    E_INVOICE = "e_invoice"


# =========================================================
# COMMON REUSABLE SCHEMAS
# =========================================================

class DocumentBase(BaseModel):
    model_config = ConfigDict(extra="allow")

    document_number: str | None = None
    document_date: date | None = None
    supplier_name: str | None = None
    supplier_gstin: str | None = None
    buyer_name: str | None = None
    buyer_gstin: str | None = None


class DocumentLine(BaseModel):
    model_config = ConfigDict(extra="allow")

    item_code: str | None = None
    description: str | None = None
    hsn_code: str | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    unit_price: Decimal | None = None
    taxable_value: Decimal | None = None
    tax_rate: Decimal | None = None
    tax_amount: Decimal | None = None
    total_amount: Decimal | None = None
    batch_number: str | None = None


class TransportDetails(BaseModel):
    vehicle_number: str | None = None
    transporter_name: str | None = None
    transporter_id: str | None = None
    driver_name: str | None = None
    from_location: str | None = None
    to_location: str | None = None


class TaxDetails(BaseModel):
    cgst: Decimal | None = None
    sgst: Decimal | None = None
    igst: Decimal | None = None
    cess: Decimal | None = None
    total_tax: Decimal | None = None


# =========================================================
# 1. PURCHASE ORDER
# =========================================================

class PurchaseOrder(DocumentBase):
    doc_type: Literal["purchase_order"] = "purchase_order"

    po_number: str
    po_date: date | None = None
    delivery_date: date | None = None

    lines: list[DocumentLine] = Field(default_factory=list)

    subtotal: Decimal | None = None
    tax_details: TaxDetails | None = None
    total_amount: Decimal | None = None

    delivery_address: str | None = None
    payment_terms: str | None = None


# =========================================================
# 2. LORRY RECEIPT
# =========================================================

class LorryReceipt(DocumentBase):
    doc_type: Literal["lorry_receipt"] = "lorry_receipt"

    lr_number: str
    lr_date: date | None = None

    vehicle_number: str | None = None
    transporter_name: str | None = None
    driver_name: str | None = None

    consignor_name: str | None = None
    consignee_name: str | None = None

    origin: str | None = None
    destination: str | None = None

    packages_count: int | None = None
    gross_weight: Decimal | None = None
    freight_amount: Decimal | None = None

    po_number: str | None = None
    invoice_number: str | None = None


# =========================================================
# 3. PACKING LIST
# =========================================================

class PackingList(DocumentBase):
    doc_type: Literal["packing_list"] = "packing_list"

    packing_list_number: str
    packing_date: date | None = None

    po_number: str | None = None
    invoice_number: str | None = None

    lines: list[DocumentLine] = Field(default_factory=list)

    total_packages: int | None = None
    total_quantity: Decimal | None = None
    gross_weight: Decimal | None = None
    net_weight: Decimal | None = None


# =========================================================
# 4. TAX INVOICE
# =========================================================

class TaxInvoice(DocumentBase):
    doc_type: Literal["tax_invoice"] = "tax_invoice"

    invoice_number: str
    invoice_date: date | None = None
    due_date: date | None = None

    po_number: str | None = None
    eway_bill_number: str | None = None

    lines: list[DocumentLine] = Field(default_factory=list)

    subtotal: Decimal | None = None
    tax_details: TaxDetails | None = None
    round_off: Decimal | None = None
    total_amount: Decimal | None = None

    place_of_supply: str | None = None
    payment_terms: str | None = None


# =========================================================
# 5. QUALITY CERTIFICATE / COA
# =========================================================

class QualityTest(BaseModel):
    test_name: str
    observed_value: str | None = None
    specification: str | None = None
    result: str | None = None


class QualityCertificate(DocumentBase):
    doc_type: Literal["quality_certificate"] = "quality_certificate"

    certificate_number: str
    certificate_date: date | None = None

    po_number: str | None = None
    invoice_number: str | None = None

    product_name: str | None = None
    item_code: str | None = None
    batch_number: str | None = None

    manufacturer: str | None = None
    test_results: list[QualityTest] = Field(default_factory=list)

    overall_result: str | None = None
    approved_by: str | None = None


# =========================================================
# 6. CREDIT NOTE
# =========================================================

class CreditNote(DocumentBase):
    doc_type: Literal["credit_note"] = "credit_note"

    credit_note_number: str
    credit_note_date: date | None = None

    original_invoice_number: str | None = None
    original_invoice_date: date | None = None
    po_number: str | None = None

    reason: str | None = None
    lines: list[DocumentLine] = Field(default_factory=list)

    taxable_value: Decimal | None = None
    tax_details: TaxDetails | None = None
    total_amount: Decimal | None = None


# =========================================================
# 7. DEBIT NOTE
# =========================================================

class DebitNote(DocumentBase):
    doc_type: Literal["debit_note"] = "debit_note"

    debit_note_number: str
    debit_note_date: date | None = None

    original_invoice_number: str | None = None
    original_invoice_date: date | None = None
    po_number: str | None = None

    reason: str | None = None
    lines: list[DocumentLine] = Field(default_factory=list)

    taxable_value: Decimal | None = None
    tax_details: TaxDetails | None = None
    total_amount: Decimal | None = None


# =========================================================
# 8. GOODS RECEIPT NOTE (GRN)
# =========================================================

class GoodsReceiptNote(DocumentBase):
    doc_type: Literal["goods_receipt_note"] = "goods_receipt_note"

    grn_number: str
    grn_date: date | None = None

    po_number: str | None = None
    invoice_number: str | None = None
    lr_number: str | None = None

    vehicle_number: str | None = None

    lines: list[DocumentLine] = Field(default_factory=list)

    received_by: str | None = None
    accepted_quantity: Decimal | None = None
    rejected_quantity: Decimal | None = None

    remarks: str | None = None


# =========================================================
# 9. E-WAY BILL
# =========================================================

class EwayBill(DocumentBase):
    doc_type: Literal["eway_bill"] = "eway_bill"

    eway_bill_number: str
    generated_date: date | None = None
    valid_until: date | None = None

    invoice_number: str | None = None
    invoice_date: date | None = None

    transporter_id: str | None = None
    transporter_name: str | None = None
    vehicle_number: str | None = None

    from_place: str | None = None
    to_place: str | None = None

    total_value: Decimal | None = None
    hsn_code: str | None = None
    transport_mode: str | None = None


# =========================================================
# 10. E-INVOICE
# =========================================================

class EInvoice(DocumentBase):
    doc_type: Literal["e_invoice"] = "e_invoice"

    irn: str
    acknowledgement_number: str | None = None
    acknowledgement_date: date | None = None

    invoice_number: str
    invoice_date: date | None = None

    seller_gstin: str | None = None
    buyer_gstin: str | None = None

    lines: list[DocumentLine] = Field(default_factory=list)

    taxable_value: Decimal | None = None
    tax_details: TaxDetails | None = None
    total_invoice_value: Decimal | None = None

    signed_qr_code: str | None = None
