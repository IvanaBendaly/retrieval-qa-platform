from pathlib import Path

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class PdfParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            from pypdf import PdfReader
            reader = PdfReader(file_path)
            units = [
                ExtractedTextUnit(text=text, unit_index=len(units), page_number=number)
                for number, page in enumerate(reader.pages, 1)
                if (text := (page.extract_text() or "").strip())
            ]
        except Exception as error:
            if isinstance(error, ParserError):
                raise
            raise ParserError(f"Could not extract PDF '{file_path.name}': {error}") from error
        if not units:
            raise EmptyExtractedTextError(
                f"PDF '{file_path.name}' contains no readable text (it may require OCR)."
            )
        metadata = reader.metadata or {}
        return ExtractionResult(
            document_type="pdf", units=units,
            title=metadata.get("/Title"), author=metadata.get("/Author"),
            metadata={"page_count": len(reader.pages)},
        )
