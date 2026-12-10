
from datetime import date
from decimal import Decimal
from pydantic import Field
from .common import DocumentBase, DocumentLine, MoneySummary


class PurchaseOrder(DocumentBase):
    po_number: str
    order_date: date | None = None
    delivery_date: date | None = None

    delivery_address: str | None = None
    payment_terms: str | None = None

    lines: list[DocumentLine] = Field(min_length=1)
    totals: MoneySummary | None = None

    status: str | None = None


