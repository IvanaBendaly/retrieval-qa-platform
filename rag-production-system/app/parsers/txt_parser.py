from pathlib import Path

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class TxtParser(BaseParser):

    def parse(self, file_path: Path) -> ExtractionResult:
        text, encoding = self.read_text_with_fallback(file_path)
        cleaned_text = text.strip()

        if not cleaned_text:
            raise EmptyExtractedTextError(
                f"Plain-text file '{file_path.name}' "
                "contains no readable text."
            )

        return ExtractionResult(
            document_type="txt",
            units=[
                ExtractedTextUnit(
                    text=cleaned_text,
                    unit_index=0,
                )
            ],
        )

    def read_text_with_fallback(self, file_path: Path) -> tuple[str, str]:
        try:
            data = file_path.read_bytes()
        except OSError as error:
            raise ParserError(
                f"Could not read text file '{file_path.name}'."
            ) from error

        for encoding in ("utf-8-sig", "windows-1252"):
            try:
                text = data.decode(encoding)
                return text, encoding
            except UnicodeDecodeError:
                continue

        raise ParserError(
            f"Could not decode text file '{file_path.name}'."
        )