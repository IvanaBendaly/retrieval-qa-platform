from pathlib import Path

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class TxtParser(BaseParser):
    """Extract UTF-8 text from a plain-text document."""

    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            text = file_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as error:
            raise ParserError(
                f"Plain-text file '{file_path.name}' is not valid UTF-8."
            ) from error
        except OSError as error:
            raise ParserError(
                f"Could not read plain-text file '{file_path.name}'."
            ) from error

        cleaned_text = text.strip()

        if not cleaned_text:
            raise EmptyExtractedTextError(
                f"Plain-text file '{file_path.name}' contains no readable text."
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