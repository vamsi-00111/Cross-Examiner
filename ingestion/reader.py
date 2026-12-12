from enum import Enum
from pydantic import BaseModel, Field
from pathlib import Path


import pymupdf


import json
from pathlib import Path
import pandas as pd
from schemas.schemas import DocumentType




class FileFormat(str, Enum):
    DIGITAL_PDF = "digital_pdf"
    SCANNED_PDF = "scanned_pdf"
    JSON = "json"
    IMAGE = "image"
    EXCEL = "excel"





def detect_file_format(file_path: str) -> FileFormat:
    """
    Detect file format using file extension.

    PDF classification:
        Extractable characters < 40  -> scanned_pdf
        Extractable characters >= 40 -> digital_pdf
    """

    suffix = Path(file_path).suffix.lower()

    # PDF
    if suffix == ".pdf":
        try:
            with pymupdf.open(file_path) as pdf:
                extracted_text = "".join(
                    page.get_text()
                    for page in pdf
                )

            if len(extracted_text.strip()) < 40:
                return FileFormat.SCANNED_PDF

            return FileFormat.DIGITAL_PDF

        except Exception as e:
            raise ValueError(f"Unable to read PDF: {e}") from e

    # JSON
    if suffix == ".json":
        return FileFormat.JSON

    # Images
    if suffix in {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".tif", ".webp"}:
        return FileFormat.IMAGE

    # Excel
    if suffix in {".xls", ".xlsx"}:
        return FileFormat.EXCEL

    raise ValueError(f"Unsupported file format: {suffix}")





class FileExtraction(BaseModel):
    file_name: str
    file_format: FileFormat

    extracted_text: str | None = None
    needs_vision: bool = False

    structured_output: dict | None = None






# 1. Read PDF
def read_pdf(file_path: str, file_format: FileFormat) -> FileExtraction:
    with pymupdf.open(file_path) as pdf:
        text = "\n".join(page.get_text() for page in pdf).strip()

    return FileExtraction(
        file_name=Path(file_path).name,
        file_format=file_format,
        extracted_text=text if len(text) >= 40 else None,
        needs_vision=len(text) < 40
    )


# 2. Read Image
def read_image(file_path: str) -> FileExtraction:
    return FileExtraction(
        file_name=Path(file_path).name,
        file_format=FileFormat.IMAGE,
        needs_vision=True
    )


# 3. Read Excel
def read_excel(file_path: str) -> FileExtraction:
    sheets = pd.read_excel(
        file_path,
        sheet_name=None,
        dtype=str
    )

    content = []

    for sheet_name, dataframe in sheets.items():
        content.append(
            f"Sheet: {sheet_name}\n"
            f"{dataframe.fillna('').to_string(index=False)}"
        )

    return FileExtraction(
        file_name=Path(file_path).name,
        file_format=FileFormat.EXCEL,
        extracted_text="\n\n".join(content),
        needs_vision=False
    )



def normalize_key(key):
    """Normalize JSON keys for case-insensitive comparison."""
    return key.lower().replace("_", "").replace("-", "")


def get_json_sections(data):
    """Collect JSON keys with their paths, excluding embedded EwbDtls."""

    sections = set()

    def traverse(value, inside_ewb_details=False):
        if isinstance(value, dict):
            for key, child in value.items():
                normalized_key = normalize_key(key)

                # Do not treat embedded E-Way Bill details as
                # an independent E-Way Bill document.
                if normalized_key == "ewbdtls":
                    traverse(child, True)
                    continue

                if not inside_ewb_details:
                    sections.add(normalized_key)

                traverse(child, inside_ewb_details)

        elif isinstance(value, list):
            for item in value:
                traverse(item, inside_ewb_details)
    traverse(data)
    
    return sections


def normalize_eway_bill_content(data: dict) -> dict:
    """Convert raw E-Way Bill JSON fields into CrossExam's canonical names."""

    vehicle_details = data.get("VehiclListDetails") or []
    vehicle_number = None

    if vehicle_details and isinstance(vehicle_details[0], dict):
        vehicle_number = vehicle_details[0].get("vehicleNo")

    raw_items = data.get("itemList") or []

    lines = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue

        lines.append({
            "hsn_code": item.get("hsnCode"),
            "item_code": item.get("hsnCode"),
            "quantity": item.get("quantity"),
            "unit": item.get("qtyUnit"),
            "taxable_value": item.get("taxableAmount"),
        })

    return {
        "eway_bill_number": data.get("ewbNo"),
        "generated_date": data.get("ewayBillDate"),
        "valid_until": data.get("validUpto"),
        "invoice_number": data.get("docNo"),
        "document_type": data.get("docType"),
        "from_gstin": data.get("fromGstin"),
        "to_gstin": data.get("toGstin"),
        "total_value": data.get("totInvValue"),
        "vehicle_number": vehicle_number,
        "lines": lines,
    }


def normalize_einvoice_content(data: dict) -> dict:
    """
    Convert raw E-Invoice JSON into CrossExam's canonical structure.

    Add field mappings here based on the actual E-Invoice JSON schema
    and the fields expected by your validators.
    """

    transaction = data.get("TranDtls") or {}
    document = data.get("DocDtls") or {}
    seller = data.get("SellerDtls") or {}
    buyer = data.get("BuyerDtls") or {}
    values = data.get("ValDtls") or {}

    raw_items = data.get("ItemList") or []

    lines = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue

        lines.append({
            "hsn_code": item.get("HsnCd"),
            "item_code": item.get("PrdDesc"),
            "description": item.get("PrdDesc"),
            "quantity": item.get("Qty"),
            "unit": item.get("Unit"),
            "unit_price": item.get("UnitPrice"),
            "taxable_value": item.get("AssAmt"),
            "gst_rate": item.get("GstRt"),
            "total_amount": item.get("TotItemVal"),
        })

    return {
        "invoice_number": document.get("No"),
        "invoice_date": document.get("Dt"),
        "invoice_type": document.get("Typ"),
        "supplier_gstin": seller.get("Gstin"),
        "buyer_gstin": buyer.get("Gstin"),
        "total_value": values.get("TotInvVal"),
        "taxable_value": values.get("AssVal"),
        "transaction_details": transaction,
        "lines": lines,
    }


def read_json(file_path):
    """Identify JSON document and normalize its content."""

    file_path = Path(file_path)

    with open(file_path, "r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object.")

    # 1. Identify document type
    declared_type = data.get("document_type")

    if declared_type:
        normalized_type = normalize_key(str(declared_type))

        if normalized_type in {"ewaybill", "eway"}:
            document_type = DocumentType.EWAY_BILL

        elif normalized_type in {"einvoice", "invoice"}:
            document_type = DocumentType.E_INVOICE

        else:
            raise ValueError(f"Unsupported document type: {declared_type}")

    else:
        sections = get_json_sections(data)

        einvoice_indicators = {
            "trandtls",
            "docdtls",
            "sellerdtls",
            "buyerdtls",
            "itemlist",
            "valdtls",
        }

        eway_indicators = {
            "ewbno",
            "ewaybilldate",
            "validupto",
            "fromgstin",
            "togstin",
            "vehicllistdetails",
        }

        einvoice_score = len(sections & einvoice_indicators)
        eway_score = len(sections & eway_indicators)

        is_einvoice = einvoice_score >= 4
        is_ewaybill = eway_score >= 3

        if is_einvoice and not is_ewaybill:
            document_type = DocumentType.E_INVOICE

        elif is_ewaybill and not is_einvoice:
            document_type = DocumentType.EWAY_BILL

        elif is_einvoice and is_ewaybill:
            raise ValueError("Ambiguous JSON document structure.")

        else:
            raise ValueError(
                f"Unknown JSON document. Detected sections: {sections}"
            )

    # 2. Normalize based on document type
    if document_type == DocumentType.EWAY_BILL:
        content = normalize_eway_bill_content(data)

    elif document_type == DocumentType.E_INVOICE:
        content = normalize_einvoice_content(data)

    else:
        raise ValueError(f"Unsupported document type: {document_type}")

    # 3. Return document type and normalized content separately
    return FileExtraction(
        file_name=file_path.name,
        file_format=FileFormat.JSON,
        needs_vision=False,
        structured_output={
            "document_type": document_type.value,
            "content": content,
        },
    )
    
    




# 5. Main dispatcher
def extract_file_content(file_path: str) -> FileExtraction:

    file_format = detect_file_format(file_path)

    if file_format in {
        FileFormat.DIGITAL_PDF,
        FileFormat.SCANNED_PDF
    }:
        return read_pdf(file_path, file_format)

    elif file_format == FileFormat.IMAGE:
        return read_image(file_path)

    elif file_format == FileFormat.EXCEL:
        return read_excel(file_path)

    elif file_format == FileFormat.JSON:
        return read_json(file_path)

    else:
        raise ValueError(f"Unsupported format: {file_format}")

if __name__ == "__main__":
    # Example usage
    test_file_path = "demo-data/files/0003_ewaybill.json"
    detected_format = detect_file_format(test_file_path)
    extraction_result = extract_file_content(test_file_path, detected_format)

    print(extraction_result)



 






