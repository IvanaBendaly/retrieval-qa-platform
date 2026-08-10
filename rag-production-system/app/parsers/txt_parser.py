from pathlib import Path

from app.parsers.base import BaseParser, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class TxtParser(BaseParser):
    MAX_EXTRACTED_CHARACTERS = 1_000_000

    def parse(self, file_path: Path) -> ExtractionResult:
        self.ensure_source_exists(file_path, "txt")
        with self.wrap_parse_errors(file_path, "txt"):
            text, encoding = self.read_text_with_fallback(file_path)
            was_truncated = len(text) > self.MAX_EXTRACTED_CHARACTERS
            text = text[: self.MAX_EXTRACTED_CHARACTERS]
            units = self.finalize_units(
                [ExtractedTextUnit(text=text, unit_index=0)],
                file_path,
                "txt",
            )

        return self.finalize_result(ExtractionResult(
            document_type="txt",
            units=units,
            metadata={
                "encoding": encoding,
                "character_count": len(units[0].text),
                "truncated": was_truncated,
                "max_extracted_characters": self.MAX_EXTRACTED_CHARACTERS,
            },
        ), file_path)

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
