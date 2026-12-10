
import json
from pathlib import Path

import fitz
from openpyxl import load_workbook


class ManualDocumentProcessor:

    def process(self, file_path: str):

        path = Path(file_path)
        extension = path.suffix.lower()

        if extension == ".json":
            content = self.read_json(path)

        elif extension in {".xlsx", ".xlsm"}:
            content = self.read_excel(path)

        elif extension == ".pdf":
            content = self.read_pdf(path)

        else:
            raise ValueError(
                f"Unsupported manual file: {extension}"
            )

        return {
            "filename": path.name,
            "source": str(path),
            "content": content,
            "extraction_method": "manual"
        }

    @staticmethod
    def read_json(path: Path):

        with path.open("r", encoding="utf-8") as file:
            return json.load(file)

    @staticmethod
    def read_excel(path: Path):

        workbook = load_workbook(
            path,
            data_only=True,
            read_only=True
        )

        result = {}

        try:
            for sheet in workbook.worksheets:

                rows = list(sheet.iter_rows(values_only=True))

                if not rows:
                    continue

                headers = [
                    str(value).strip() if value is not None
                    else f"column_{i}"
                    for i, value in enumerate(rows[0])
                ]

                records = []

                for row in rows[1:]:

                    if not any(value is not None for value in row):
                        continue

                    records.append({
                        headers[i]: value
                        for i, value in enumerate(row)
                        if i < len(headers)
                    })

                result[sheet.title] = records

        finally:
            workbook.close()

        return result

    @staticmethod
    def read_pdf(path: Path):

        result = []

        with fitz.open(path) as pdf:

            for page_number, page in enumerate(pdf, start=1):

                result.append({
                    "page": page_number,
                    "text": page.get_text("text")
                })

        return result
