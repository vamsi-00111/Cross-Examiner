
from datetime import date
from decimal import Decimal
from .common import DocumentBase


class LorryReceipt(DocumentBase):
    lr_number: str
    lr_date: date | None = None

    po_number: str | None = None
    invoice_number: str | None = None

    transporter_name: str | None = None
    vehicle_number: str | None = None
    driver_name: str | None = None

    source_location: str | None = None
    destination_location: str | None = None

    consignor: str | None = None
    consignee: str | None = None

    number_of_packages: int | None = None
    gross_weight: Decimal | None = None
    net_weight: Decimal | None = None

    freight_amount: Decimal | None = None
    delivery_date: date | None = None
