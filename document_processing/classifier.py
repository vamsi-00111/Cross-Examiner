
from pathlib import Path
from enum import Enum
from dataclasses import dataclass
import fitz


class DocumentCategory(str, Enum):
    JSON = "json"
    EXCEL = "excel"
    DIGITAL_PDF = "digital_pdf"
    SCANNED_PDF = "scanned_pdf"
    MIXED_PDF = "mixed_pdf"
    IMAGE = "image"
    UNSUPPORTED = "unsupported"


class ProcessingType(str, Enum):
    MANUAL = "manual"
    VISION = "vision"
    HYBRID = "hybrid"
    REJECT = "reject"


@dataclass
class DocumentInfo:
    filename: str
    extension: str
    category: DocumentCategory
    processing_type: ProcessingType
    reason: str


class DocumentClassifier:

    EXTENSION_MAP = {
        ".json": DocumentCategory.JSON,
        ".xlsx": DocumentCategory.EXCEL,
        ".xlsm": DocumentCategory.EXCEL,
        ".pdf": None,
        ".jpg": DocumentCategory.IMAGE,
        ".jpeg": DocumentCategory.IMAGE,
        ".png": DocumentCategory.IMAGE,
        ".webp": DocumentCategory.IMAGE,
        ".tiff": DocumentCategory.IMAGE,
        ".tif": DocumentCategory.IMAGE,
    }

    def classify(self, file_path: str | Path) -> DocumentInfo:

        path = Path(file_path)
        extension = path.suffix.lower()

        if extension not in self.EXTENSION_MAP:
            return self._result(
                path, DocumentCategory.UNSUPPORTED,
                ProcessingType.REJECT,
                "Unsupported file extension"
            )

        if not path.is_file():
            raise FileNotFoundError(path)

        # JSON
        if extension == ".json":
            return self._result(
                path, DocumentCategory.JSON,
                ProcessingType.MANUAL,
                "Structured JSON document"
            )

        # Excel
        if extension in {".xlsx", ".xlsm"}:
            return self._result(
                path, DocumentCategory.EXCEL,
                ProcessingType.MANUAL,
                "Structured Excel document"
            )

        # Images
        if self.EXTENSION_MAP[extension] == DocumentCategory.IMAGE:

            if not self._is_image(path):
                return self._result(
                    path, DocumentCategory.UNSUPPORTED,
                    ProcessingType.REJECT,
                    "Invalid image signature"
                )

            return self._result(
                path, DocumentCategory.IMAGE,
                ProcessingType.VISION,
                "Image requires visual field extraction"
            )

        # PDF
        if extension == ".pdf":
            return self._classify_pdf(path)

    def _classify_pdf(self, path: Path) -> DocumentInfo:

        if not path.read_bytes().startswith(b"%PDF-"):
            return self._result(
                path, DocumentCategory.UNSUPPORTED,
                ProcessingType.REJECT,
                "Invalid PDF signature"
            )

        with fitz.open(path) as pdf:

            if pdf.page_count == 0:
                return self._result(
                    path, DocumentCategory.UNSUPPORTED,
                    ProcessingType.REJECT,
                    "PDF contains no pages"
                )

            text_pages = 0
            scanned_pages = 0

            for page in pdf:

                text = page.get_text("text").strip()

                if len(text) >= 30:
                    text_pages += 1
                else:
                    scanned_pages += 1

            # Entire PDF is digital
            if text_pages == pdf.page_count:
                return self._result(
                    path, DocumentCategory.DIGITAL_PDF,
                    ProcessingType.MANUAL,
                    "Digital PDF with extractable text"
                )

            # Entire PDF is scanned
            if scanned_pages == pdf.page_count:
                return self._result(
                    path, DocumentCategory.SCANNED_PDF,
                    ProcessingType.VISION,
                    "Scanned PDF requiring vision extraction"
                )

            # PDF has both types of pages
            return self._result(
                path, DocumentCategory.MIXED_PDF,
                ProcessingType.HYBRID,
                "PDF contains both digital and scanned pages"
            )

    @staticmethod
    def _is_image(path: Path) -> bool:

        signatures = {
            ".jpg": lambda b: b.startswith(b"\xff\xd8\xff"),
            ".jpeg": lambda b: b.startswith(b"\xff\xd8\xff"),
            ".png": lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"),
            ".webp": lambda b: (
                b.startswith(b"RIFF") and b[8:12] == b"WEBP"
            ),
            ".tif": lambda b: b.startswith(
                (b"II*\x00", b"MM\x00*")
            ),
            ".tiff": lambda b: b.startswith(
                (b"II*\x00", b"MM\x00*")
            ),
        }

        signature_check = signatures.get(path.suffix.lower())

        if signature_check is None:
            return False

        with path.open("rb") as file:
            header = file.read(12)

        return signature_check(header)

    @staticmethod
    def _result(path, category, processing, reason):

        return DocumentInfo(
            filename=path.name,
            extension=path.suffix.lower(),
            category=category,
            processing_type=processing,
            reason=reason
        )
