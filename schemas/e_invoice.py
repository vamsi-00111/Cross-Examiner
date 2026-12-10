
from datetime import date
from typing import Literal

from .common import DocumentType
from .tax_invoice import TaxInvoice


class EInvoice(TaxInvoice):

    document_type: Literal[DocumentType.E_INVOICE] = (
        DocumentType.E_INVOICE
    )

    # IRP registration details
    irn: str
    acknowledgement_number: str
    acknowledgement_date: date

    # Signed information returned by IRP
    signed_invoice: str | None = None
    signed_qr_code: str | None = None
