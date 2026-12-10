
from datetime import date
from decimal import Decimal
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict


class Schema(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
    )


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

class IssueSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"



class Address(Schema):
    line1: str | None = None
    line2: str | None = None
    city: str | None = None
    state: str | None = None
    pincode: str | None = None
    country: str = "India"


class Party(Schema):
    name: str
    gstin: str | None = None
    address: Address | None = None
    contact: str | None = None
    email: str | None = None


class DocumentLine(Schema):
    line_number: int | None = None
    description: str
    sku: str | None = None
    hsn_code: str | None = None
    quantity: Decimal = Field(gt=0)
    unit: str | None = None
    unit_price: Decimal | None = Field(default=None, ge=0)
    taxable_amount: Decimal | None = Field(default=None, ge=0)
    batch_number: str | None = None


class TaxBreakdown(Schema):
    cgst: Decimal = Field(default=Decimal("0"), ge=0)
    sgst: Decimal = Field(default=Decimal("0"), ge=0)
    igst: Decimal = Field(default=Decimal("0"), ge=0)
    cess: Decimal = Field(default=Decimal("0"), ge=0)


class MoneySummary(Schema):
    currency: str = "INR"
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    discount: Decimal | None = None
    freight: Decimal | None = None
    round_off: Decimal | None = None
    total: Decimal | None = None


class DocumentBase(Schema):
    document_id: str
    document_type: DocumentType
    document_number: str | None = None
    issue_date: date | None = None
    supplier: Party | None = None
    buyer: Party | None = None
    source_file: str | None = None
