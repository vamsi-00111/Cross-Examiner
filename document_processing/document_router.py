
from document_processing.classifier import (
    DocumentClassifier,
    ProcessingType
)

from document_processing.manual_classfier import (
    ManualDocumentProcessor
)

from document_processing.vision_docs import (
    VisionDocumentProcessor
)


class DocumentRouter:

    def __init__(self):

        self.classifier = DocumentClassifier()
        self.manual_processor = ManualDocumentProcessor()
        self.vision_processor = VisionDocumentProcessor()

    def process(self, file_path: str):

        # Step 1: Classify document
        info = self.classifier.classify(file_path)

        # Step 2: Decide processing pipeline
        if info.processing_type == ProcessingType.MANUAL:

            extracted_data = self.manual_processor.process(
                file_path
            )

            return {
                "filename": info.filename,
                "category": info.category.value,
                "processing": "manual",
                "data": extracted_data
            }

        elif info.processing_type == ProcessingType.VISION:

            pages = self.vision_processor.prepare(file_path)

            return {
                "filename": info.filename,
                "category": info.category.value,
                "processing": "vision",
                "pages": pages
            }

        return {
            "filename": info.filename,
            "category": info.category.value,
            "processing": "rejected",
            "reason": info.reason
        }


if __name__=="__main__":

    router = DocumentRouter()

    result = router.process(
        "crossexam-project/demo-data/files/0001_coa_1.pdf"
    )

    print(result)