
from datetime import date
from decimal import Decimal
from pydantic import Field
from .common import DocumentBase, Schema


class GoodsReceiptLine(Schema):
    description: str
    sku: str | None = None

    ordered_quantity: Decimal | None = None
    received_quantity: Decimal = Field(ge=0)
    accepted_quantity: Decimal = Field(ge=0)
    rejected_quantity: Decimal = Field(ge=0)

    unit: str | None = None
    batch_number: str | None = None

    rejection_reason: str | None = None


class GoodsReceipt(DocumentBase):
    grn_number: str
    grn_date: date

    po_number: str
    invoice_number: str | None = None
    lr_number: str | None = None

    received_by: str | None = None
    warehouse_location: str | None = None

    vehicle_number: str | None = None

    lines: list[GoodsReceiptLine] = Field(min_length=1)

    total_packages: int | None = None
    remarks: str | None = None
