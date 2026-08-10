import re
from pathlib import Path

from app.parsers.base import BaseParser
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
LIST_PATTERN = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+?)\s*$")
FENCE_PATTERN = re.compile(r"^\s*(```|~~~)")


class MarkdownParser(BaseParser):

    def parse(self, file_path: Path) -> ExtractionResult:
        self.ensure_source_exists(file_path, "markdown")
        with self.wrap_parse_errors(file_path, "markdown", (UnicodeDecodeError, OSError)):
            text = file_path.read_text(encoding="utf-8-sig")
            units = self.finalize_units(
                self._split_into_sections(text),
                file_path,
                "markdown",
            )

        return self.finalize_result(ExtractionResult(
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
        ), file_path)

    @staticmethod
    def _split_into_sections(text: str) -> list[ExtractedTextUnit]:
        units: list[ExtractedTextUnit] = []
        current_heading: str | None = None
        paragraph_lines: list[str] = []
        code_lines: list[str] = []
        in_code = False
        in_front_matter = text.startswith("---\n") or text.startswith("---\r\n")

        def append_paragraph() -> None:
            cleaned_text = BaseParser.normalize_text("\n".join(paragraph_lines))

            if cleaned_text:
                units.append(
                    ExtractedTextUnit(
                        text=cleaned_text,
                        unit_index=len(units),
                        section_title=current_heading,
                        unit_type="paragraph",
                        source_location={"section": current_heading},
                    )
                )
            paragraph_lines.clear()

        def append_code() -> None:
            cleaned_text = "\n".join(code_lines).strip()
            if cleaned_text:
                units.append(
                    ExtractedTextUnit(
                        text=cleaned_text,
                        unit_index=len(units),
                        section_title=current_heading,
                        unit_type="code",
                        source_location={"section": current_heading},
                    )
                )
            code_lines.clear()

        for line_index, line in enumerate(text.splitlines()):
            if in_front_matter:
                if line_index > 0 and line.strip() == "---":
                    in_front_matter = False
                continue

            if FENCE_PATTERN.match(line):
                if in_code:
                    append_code()
                    in_code = False
                else:
                    append_paragraph()
                    in_code = True
                continue

            if in_code:
                code_lines.append(line)
                continue

            heading_match = HEADING_PATTERN.match(line)

            if heading_match:
                append_paragraph()
                current_heading = heading_match.group(2).strip()
                units.append(
                    ExtractedTextUnit(
                        text=current_heading,
                        unit_index=len(units),
                        section_title=current_heading,
                        unit_type="heading",
                        source_location={
                            "section": current_heading,
                            "level": len(heading_match.group(1)),
                        },
                    )
                )
                continue

            list_match = LIST_PATTERN.match(line)
            if list_match:
                append_paragraph()
                units.append(
                    ExtractedTextUnit(
                        text=list_match.group(1).strip(),
                        unit_index=len(units),
                        section_title=current_heading,
                        unit_type="list_item",
                        source_location={"section": current_heading},
                    )
                )
                continue

            if not line.strip():
                append_paragraph()
                continue

            paragraph_lines.append(line)

        if in_code:
            append_code()
        append_paragraph()

        return units
