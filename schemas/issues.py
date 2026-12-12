
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from schemas import (
    PurchaseOrder,
    LorryReceipt,
    PackingList,
    TaxInvoice,
    QualityCertificate,
    CreditNote,
    DebitNote,
    GoodsReceiptNote,
    EwayBill,
    EInvoice,
)


# =========================================================
# DOCUMENT UNION
# =========================================================

DocumentSchema = Annotated[
    PurchaseOrder
    | LorryReceipt
    | PackingList
    | TaxInvoice
    | QualityCertificate
    | CreditNote
    | DebitNote
    | GoodsReceiptNote
    | EwayBill
    | EInvoice,
    Field(discriminator="doc_type"),
]


# =========================================================
# ISSUE ENUMS
# =========================================================

class IssueSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    BLOCKER = "blocker"


class IssueCategory(str, Enum):
    MISSING_DOCUMENT = "missing_document"
    MISSING_FIELD = "missing_field"
    DATA_MISMATCH = "data_mismatch"
    QUANTITY_MISMATCH = "quantity_mismatch"
    PRICE_MISMATCH = "price_mismatch"
    TAX_MISMATCH = "tax_mismatch"
    DUPLICATE_DOCUMENT = "duplicate_document"
    INVALID_DOCUMENT = "invalid_document"
    DATE_MISMATCH = "date_mismatch"
    SUPPLIER_MISMATCH = "supplier_mismatch"
    TRANSPORT_MISMATCH = "transport_mismatch"
    QUALITY_ISSUE = "quality_issue"
    OTHER = "other"


# =========================================================
# PROOF / EVIDENCE
# =========================================================

class IssueProof(BaseModel):
    document_type: str
    document_number: str | None = None

    field_name: str | None = None

    # Value found in the document
    actual_value: str | None = None

    # Value expected from another document or rule
    expected_value: str | None = None

    # Supporting source information
    page_number: int | None = None
    source_text: str | None = None

    explanation: str | None = None


# =========================================================
# ISSUE SCHEMA
# =========================================================

class ValidationIssue(BaseModel):
    issue_id: str = Field(
        default_factory=lambda: str(uuid4())
    )

    category: IssueCategory
    severity: IssueSeverity

    title: str
    description: str

    # Documents responsible for this issue
    related_documents: list[str] = Field(
        default_factory=list
    )

    # Evidence supporting the issue
    proof: list[IssueProof] = Field(
        default_factory=list
    )

    # Recommended next step
    suggested_action: str | None = None

    requires_human_review: bool = False

    detected_at: datetime = Field(
        default_factory=datetime.utcnow
    )


# =========================================================
# DOCUMENT PACK STATUS
# =========================================================

class PackStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"
    BLOCKED = "blocked"
    APPROVED = "approved"


# =========================================================
# COMPLETE DOCUMENT PACK
# =========================================================

class DocumentPack(BaseModel):

    pack_id: str = Field(
        default_factory=lambda: str(uuid4())
    )

    reference_number: str | None = None

    # All documents belonging to this transaction
    documents: list[DocumentSchema] = Field(
        default_factory=list
    )

    # Issues discovered during cross-document validation
    issues: list[ValidationIssue] = Field(
        default_factory=list
    )

    status: PackStatus = PackStatus.PENDING

    created_at: datetime = Field(
        default_factory=datetime.utcnow
    )

    updated_at: datetime = Field(
        default_factory=datetime.utcnow
    )

    # Overall validation information
    validation_completed: bool = False

    total_documents: int = 0
    total_issues: int = 0
