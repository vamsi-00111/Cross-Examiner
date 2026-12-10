
from datetime import date
from decimal import Decimal
from pydantic import Field
from .common import (
    DocumentBase,
    DocumentLine,
    MoneySummary,
    TaxBreakdown,
)


class TaxInvoice(DocumentBase):
    invoice_number: str
    invoice_date: date

    po_number: str | None = None
    lr_number: str | None = None
    eway_bill_number: str | None = None

    place_of_supply: str | None = None
    reverse_charge: bool = False

    lines: list[DocumentLine] = Field(min_length=1)

    tax_breakdown: TaxBreakdown | None = None
    totals: MoneySummary

    irn: str | None = None
    acknowledgement_number: str | None = None
    acknowledgement_date: date | None = None
