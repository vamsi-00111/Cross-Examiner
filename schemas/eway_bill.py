
from datetime import datetime
from decimal import Decimal

from pydantic import Field

from .common import DocumentBase, Schema


class EWayBillItem(Schema):
    hsn_code: str
    quantity: Decimal = Field(gt=0)
    unit: str | None = None
    taxable_amount: Decimal = Field(ge=0)


class EWayBillVehicle(Schema):
    vehicle_number: str


class EWayBill(DocumentBase):
    eway_bill_number: str
    eway_bill_date: datetime
    valid_until: datetime | None = None

    from_gstin: str
    to_gstin: str

    document_number: str
    document_type_code: str

    total_invoice_value: Decimal = Field(ge=0)

    items: list[EWayBillItem] = Field(min_length=1)

    vehicles: list[EWayBillVehicle] = Field(min_length=1)
