
from pathlib import Path
import fitz


class VisionDocumentProcessor:

    def prepare(self, file_path: str):

        path = Path(file_path)
        extension = path.suffix.lower()

        if extension == ".pdf":
            return self._pdf_to_images(path)

        if extension in {
            ".jpg", ".jpeg", ".png",
            ".webp", ".tif", ".tiff"
        }:
            return self._read_image(path)

        raise ValueError(
            f"Vision processing not supported: {extension}"
        )

    @staticmethod
    def _pdf_to_images(path: Path):

        pages = []

        with fitz.open(path) as pdf:

            for page_number, page in enumerate(pdf, start=1):

                pixmap = page.get_pixmap(
                    matrix=fitz.Matrix(2, 2),
                    alpha=False
                )

                pages.append({
                    "page_number": page_number,
                    "image_bytes": pixmap.tobytes("png"),
                    "format": "png"
                })

        return pages

    @staticmethod
    def _read_image(path: Path):

        with path.open("rb") as file:
            image_bytes = file.read()

        return [{
            "page_number": 1,
            "image_bytes": image_bytes,
            "format": path.suffix.lower().replace(".", "")
        }]
