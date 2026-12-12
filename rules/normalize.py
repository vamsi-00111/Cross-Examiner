
import re
from decimal import Decimal, InvalidOperation
from datetime import datetime, date
from typing import Any


# --------------------------------------------------
# 1. GENERAL TEXT NORMALIZATION
# --------------------------------------------------

def clean_text(value: Any) -> str | None:
    if value is None:
        return None

    text = str(value).strip()

    if not text or text.lower() in {
        "none", "null", "nan", "n/a", "na", "-"
    }:
        return None

    text = re.sub(r"\s+", " ", text)

    return text


# --------------------------------------------------
# 2. DATE NORMALIZATION
# Output: YYYY-MM-DD
# --------------------------------------------------

from datetime import datetime, date


def normalize_date(value):
    if value is None:
        return None

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    value = str(value).strip()

    formats = [
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
        "%Y-%m-%d",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue

    return None


# --------------------------------------------------
# 3. DOCUMENT NUMBER NORMALIZATION
# PO, GRN, INVOICE, CREDIT NOTE, DEBIT NOTE
# --------------------------------------------------

def normalize_document_number(value: Any) -> str | None:
    value = clean_text(value)

    if not value:
        return None

    value = value.upper()

    # Remove common document labels
    value = re.sub(
        r"^(P\.?O\.?|PURCHASE ORDER|GRN|GOODS RECEIPT NOTE|"
        r"INVOICE NO|INVOICE NUMBER|BILL NO|"
        r"DOCUMENT NO)\s*[:#\-]?\s*",
        "",
        value,
        flags=re.I
    )

    # Remove spaces and punctuation
    value = re.sub(r"[^A-Z0-9]", "", value)

    return value or None


def normalize_po_number(value: Any) -> str | None:
    return normalize_document_number(value)


def normalize_grn_number(value: Any) -> str | None:
    return normalize_document_number(value)


def normalize_invoice_number(value: Any) -> str | None:
    return normalize_document_number(value)


# --------------------------------------------------
# 4. VEHICLE NUMBER NORMALIZATION
# Indian registration number
# --------------------------------------------------

def normalize_vehicle_number(value: Any) -> str | None:
    value = clean_text(value)

    if not value:
        return None

    value = value.upper()

    # Remove labels
    value = re.sub(
        r"^(VEHICLE NO|VEHICLE NUMBER|"
        r"REGISTRATION NO|REG NO|"
        r"TRUCK NO|LORRY NO)\s*[:#\-]?\s*",
        "",
        value,
        flags=re.I
    )

    # Remove spaces and special characters
    value = re.sub(r"[^A-Z0-9]", "", value)

    # Common Indian registration pattern:
    # AP39AB1234, TS09CD1234, KA01A1234
    pattern = r"^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{1,4}$"

    if re.fullmatch(pattern, value):
        return value

    return None


# --------------------------------------------------
# 5. GSTIN NORMALIZATION
# --------------------------------------------------

def normalize_gstin(value: Any) -> str | None:
    value = clean_text(value)

    if not value:
        return None

    value = value.upper()

    value = re.sub(
        r"^(GSTIN|GST NO|GST NUMBER|GSTIN NO)\s*[:#\-]?\s*",
        "",
        value,
        flags=re.I
    )

    value = re.sub(r"[^A-Z0-9]", "", value)

    # Basic GSTIN structure check
    pattern = (
        r"^[0-9]{2}"
        r"[A-Z]{5}[0-9]{4}[A-Z]"
        r"[1-9A-Z]Z[0-9A-Z]$"
    )

    if re.fullmatch(pattern, value):
        return value

    return None


# --------------------------------------------------
# 6. AMOUNT NORMALIZATION
# Output: Decimal
# --------------------------------------------------

def normalize_amount(value: Any) -> Decimal | None:
    if value is None:
        return None

    if isinstance(value, Decimal):
        return value

    if isinstance(value, (int, float)):
        return Decimal(str(value))

    value = clean_text(value)

    if not value:
        return None

    value = value.upper()

    # Handle accounting negative values: (1000)
    is_negative = value.startswith("(") and value.endswith(")")

    value = value.strip("()")

    # Remove currency symbols and labels
    value = re.sub(
        r"(INR|RS\.?|RUPEES|₹|USD|EUR|TOTAL|AMOUNT)\s*",
        "",
        value,
        flags=re.I
    )

    # Remove commas and spaces
    value = value.replace(",", "").replace(" ", "")

    # Handle DR/CR suffix
    if value.endswith("DR"):
        value = value[:-2]
        is_negative = True

    elif value.endswith("CR"):
        value = value[:-2]

    # Allow only valid numeric representations
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", value):
        return None

    try:
        amount = Decimal(value)

        if is_negative:
            amount = -abs(amount)

        return amount.quantize(Decimal("0.01"))

    except InvalidOperation:
        return None


# --------------------------------------------------
# 7. PERCENTAGE NORMALIZATION
# --------------------------------------------------

def normalize_percentage(value: Any) -> Decimal | None:
    value = clean_text(value)

    if not value:
        return None

    value = value.replace("%", "").strip()

    try:
        return Decimal(value)
    except InvalidOperation:
        return None


# --------------------------------------------------
# 8. GST RATE NORMALIZATION
# --------------------------------------------------

def normalize_gst_rate(value: Any) -> Decimal | None:
    rate = normalize_percentage(value)

    if rate is None:
        return None

    # Common Indian GST rates.
    valid_rates = {
        Decimal("0"),
        Decimal("0.1"),
        Decimal("0.25"),
        Decimal("3"),
        Decimal("5"),
        Decimal("6"),
        Decimal("12"),
        Decimal("18"),
        Decimal("28"),
    }

    if rate in valid_rates:
        return rate

    return None


# --------------------------------------------------
# 9. HSN NORMALIZATION
# --------------------------------------------------

def normalize_hsn(value: Any) -> str | None:
    value = clean_text(value)

    if not value:
        return None

    value = re.sub(r"[^0-9]", "", value)

    # HSN commonly has 4, 6 or 8 digits
    if re.fullmatch(r"\d{4}|\d{6}|\d{8}", value):
        return value

    return None


# --------------------------------------------------
# 10. GENERIC NORMALIZATION
# --------------------------------------------------

def normalize_identifier(value: Any) -> str | None:
    value = clean_text(value)

    if not value:
        return None

    return re.sub(
        r"[^A-Z0-9]",
        "",
        value.upper()
    )

# --------------------------------------------------
# 11. QUANTITY, SKU, BATCH & UOM NORMALIZATION
# --------------------------------------------------

def normalize_quantity(value: Any) -> Decimal | None:
    """Preserves up to 4 decimal places for weights/volumes (e.g., 12.500 kg)."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))

    value = clean_text(value)
    if not value:
        return None

    # Strip trailing units if attached (e.g., "100 PCS" -> "100")
    value = re.sub(r"[A-Za-z\s,]+$", "", value).replace(",", "").strip()
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", value):
        return None

    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def normalize_sku(value: Any) -> str | None:
    """Normalizes item_code / SKU for dictionary lookups."""
    return normalize_identifier(value)


def normalize_batch(value: Any) -> str | None:
    """Normalizes batch numbers."""
    return normalize_identifier(value)


UOM_ALIASES = {
    "PCS": "PCS", "PC": "PCS", "PIECE": "PCS", "PIECES": "PCS", "NOS": "PCS", "NO": "PCS", "UNIT": "PCS", "UNITS": "PCS",
    "KG": "KG", "KGS": "KG", "KILOGRAM": "KG", "KILOGRAMS": "KG",
    "GM": "GM", "GMS": "GM", "G": "GM", "GRAM": "GM", "GRAMS": "GM",
    "MT": "MT", "TON": "MT", "TONS": "MT", "METRICTON": "MT",
    "LTR": "LTR", "LTRS": "LTR", "L": "LTR", "LITER": "LTR", "LITRE": "LTR",
    "ML": "ML", "MILLILITER": "ML",
    "BOX": "BOX", "BOXES": "BOX", "BX": "BOX",
    "PKT": "PKT", "PACK": "PKT", "PACKS": "PKT", "PACKET": "PKT",
}

def normalize_uom(value: Any) -> str | None:
    cleaned = normalize_identifier(value)
    if not cleaned:
        return None
    return UOM_ALIASES.get(cleaned, cleaned)

