from datetime import date
from decimal import Decimal
from .common import DocumentBase, Schema


class QualityParameter(Schema):
    parameter_name: str
    measured_value: Decimal | str
    unit: str | None = None
    specification_min: Decimal | None = None
    specification_max: Decimal | None = None
    result: str | None = None


class QualityCertificate(DocumentBase):
    certificate_number: str
    certificate_date: date | None = None

    po_number: str | None = None
    invoice_number: str | None = None

    product_name: str | None = None
    sku: str | None = None
    batch_number: str | None = None

    laboratory_name: str | None = None
    sample_date: date | None = None

    parameters: list[QualityParameter] = []
    overall_result: str | None = None