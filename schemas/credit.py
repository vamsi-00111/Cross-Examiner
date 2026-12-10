
from datetime import date
from pydantic import Field
from .common import (
    DocumentBase,
    DocumentLine,
    MoneySummary,
    TaxBreakdown,
)


class CreditNote(DocumentBase):
    credit_note_number: str
    credit_note_date: date

    original_invoice_number: str
    original_invoice_date: date | None = None

    po_number: str | None = None
    reason: str | None = None

    lines: list[DocumentLine] = Field(default_factory=list)

    tax_breakdown: TaxBreakdown | None = None
    totals: MoneySummary
