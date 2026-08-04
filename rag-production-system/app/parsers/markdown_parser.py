import re
from pathlib import Path

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


class MarkdownParser(BaseParser):
    """Extract Markdown text while retaining ATX heading boundaries."""

    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            text = file_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as error:
            raise ParserError(
                f"Markdown file '{file_path.name}' is not valid UTF-8."
            ) from error
        except OSError as error:
            raise ParserError(
                f"Could not read Markdown file '{file_path.name}'."
            ) from error

        units = self._split_into_sections(text)

        if not units:
            raise EmptyExtractedTextError(
                f"Markdown file '{file_path.name}' contains no readable text."
            )

        return ExtractionResult(
            document_type="markdown",
            units=units,
            title=next(
                (
                    unit.section_title
                    for unit in units
                    if unit.section_title
                ),
                None,
            ),
        )

    @staticmethod
    def _split_into_sections(text: str) -> list[ExtractedTextUnit]:
        units: list[ExtractedTextUnit] = []
        current_heading: str | None = None
        current_lines: list[str] = []

        def append_section() -> None:
            cleaned_text = "\n".join(current_lines).strip()

            if cleaned_text:
                units.append(
                    ExtractedTextUnit(
                        text=cleaned_text,
                        unit_index=len(units),
                        section_title=current_heading,
                    )
                )

        for line in text.splitlines():
            heading_match = HEADING_PATTERN.match(line)

            if heading_match:
                append_section()
                current_heading = heading_match.group(2).strip()
                current_lines = []
                continue

            current_lines.append(line)

        append_section()

        return units