from pathlib import Path

from app.parsers.base import (
    BaseParser,
    EmptyExtractedTextError,
    ParserError,
)
from app.schemas.extraction import (
    ExtractedTextUnit,
    ExtractionResult,
)


class PdfParser(BaseParser):

    @staticmethod
    def _open_reader(file_path: Path):
        from pypdf import PdfReader

        return PdfReader(file_path)

    @staticmethod
    def _ocr_page(file_path: Path, page_index: int) -> str:
        import pypdfium2
        import pytesseract

        document = pypdfium2.PdfDocument(file_path)
        try:
            image = document[page_index].render(scale=2).to_pil()
            return (pytesseract.image_to_string(image) or "").strip()
        finally:
            document.close()

    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            reader = self._open_reader(file_path)
            units: list[ExtractedTextUnit] = []

            for page_index, page in enumerate(reader.pages):
                page_number = page_index + 1
                text = (page.extract_text() or "").strip()

                if not text:
                    text = self._ocr_page(file_path, page_index).strip()

                if not text:
                    continue

                units.append(
                    ExtractedTextUnit(
                        text=text,
                        unit_index=len(units),
                        page_number=page_number,
                    )
                )

        except Exception as error:
            raise ParserError(
                f"Could not extract PDF '{file_path.name}': {error}"
            ) from error

        if not units:
            raise EmptyExtractedTextError(
                f"PDF '{file_path.name}' contains no readable text."
            )

        metadata = reader.metadata or {}

        return ExtractionResult(
            document_type="pdf",
            units=units,
            title=metadata.get("/Title"),
            author=metadata.get("/Author"),
            metadata={
                "page_count": len(reader.pages),
            },
        )
