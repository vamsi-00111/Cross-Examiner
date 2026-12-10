
from decimal import Decimal
from pydantic import Field
from .common import DocumentBase, DocumentLine


class PackingList(DocumentBase):
    packing_list_number: str
    packing_date: str | None = None

    po_number: str | None = None
    invoice_number: str | None = None
    lr_number: str | None = None

    vehicle_number: str | None = None

    total_packages: int | None = None
    gross_weight: Decimal | None = None
    net_weight: Decimal | None = None

    lines: list[DocumentLine] = Field(min_length=1)
