
from pydantic import Field
from .common import Schema
from .po import PurchaseOrder
from .lorry_receipt import LorryReceipt
from .packing import PackingList
from .tax_invoice import TaxInvoice
from .quality_certificate import QualityCertificate
from .credit import CreditNote
from .debit import DebitNote
from .issues import IssueCollection
from .grn import GoodsReceipt


class OrderPack(Schema):
    pack_id: str

    # One purchase order is the anchor.
    purchase_order: PurchaseOrder

    # Documents associated with this order.
    lorry_receipts: list[LorryReceipt] = Field(
        default_factory=list
    )

    packing_lists: list[PackingList] = Field(
        default_factory=list
    )

    goods_receipt_notes: list[GoodsReceipt] = Field(
        default_factory=list
    )
    tax_invoices: list[TaxInvoice] = Field(
        default_factory=list
    )

    quality_certificates: list[QualityCertificate] = Field(
        default_factory=list
    )

    credit_notes: list[CreditNote] = Field(
        default_factory=list
    )

    debit_notes: list[DebitNote] = Field(
        default_factory=list
    )

    # All findings from all validation stages.
    issues: IssueCollection = Field(
        default_factory=IssueCollection
    )