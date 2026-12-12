
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal


Severity = Literal["info", "block"]

Route = Literal[
    "auto_approve",
    "investigate",
    "human_review",
    "wait",
]


@dataclass
class Issue:
    code: str
    severity: Severity
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class POSnapshot:
    po_number: str
    supplier_gstin: str
    lines: dict[str, dict[str, Any]]

    buyer_gstin: str | None = None
    po_date: str | None = None
    total_amount: Decimal | None = None


@dataclass
class GRNSnapshot:
    grn_number: str
    received_date: str | None
    vehicle_no: str | None
    lines: dict[str, dict[str, Any]]


@dataclass
class PackSnapshot:
    # Every uploaded document and its extracted information
    documents: list[dict[str, Any]]

    # Reference documents extracted into typed snapshots
    po: POSnapshot | None
    grns: list[GRNSnapshot]

    # Product master: SKU -> product information
    products: dict[str, dict[str, Any]]

    # Business tolerances
    price_tolerance_pct: Decimal
    qty_tolerance_pct: Decimal
    eway_value_tolerance_pct: Decimal

    # Additional business rules
    min_shelf_life_days: int
    confidence_threshold: float

    duplicate_hits: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class MatchResult:
    ok: bool
    route: Route
    issues: list[Issue]

    invoice_total: Decimal
    payable_amount: Decimal
    debit_note_amount: Decimal

    # Detailed comparison for each invoice line
    lines: list[dict[str, Any]]

    # Useful audit information
    checked_documents: list[str] = field(default_factory=list)
