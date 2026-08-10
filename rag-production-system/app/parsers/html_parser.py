from html.parser import HTMLParser
from pathlib import Path

from app.parsers.base import BaseParser
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class _ReadableHTMLParser(HTMLParser):
    block_tags = {"p", "div", "article", "section"}
    heading_tags = {"h1", "h2", "h3", "h4", "h5", "h6"}
    ignored_tags = {"script", "style", "noscript", "svg", "nav", "footer", "form"}
    table_cell_tags = {"td", "th"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignored_depth = 0
        self.title_parts: list[str] = []
        self.in_title = False
        self.current_heading: str | None = None
        self.active_tag: str | None = None
        self.active_parts: list[str] = []
        self.blocks: list[tuple[str, str, str | None, dict[str, str | int | None]]] = []
        self.list_depth = 0
        self.table_row = 0
        self.table_cell = 0
        self.in_table_row = False

    @property
    def title(self) -> str | None:
        title = BaseParser.normalize_text(" ".join(self.title_parts))
        return title or None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.ignored_tags:
            self.ignored_depth += 1
            return
        if self.ignored_depth:
            return
        if tag == "title":
            self.in_title = True
        elif tag == "tr":
            self.table_row += 1
            self.table_cell = 0
            self.in_table_row = True
        elif tag in self.table_cell_tags:
            self.table_cell += 1
            self._start_block(tag)
        elif tag == "li":
            self.list_depth += 1
            self._start_block(tag)
        elif tag in self.block_tags or tag in self.heading_tags:
            self._start_block(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.ignored_tags:
            if self.ignored_depth:
                self.ignored_depth -= 1
            return
        if self.ignored_depth:
            return
        if tag == "title":
            self.in_title = False
        elif tag in self.table_cell_tags:
            self._flush_active(tag)
        elif tag == "tr":
            self.in_table_row = False
        elif tag == "li":
            self._flush_active(tag)
            self.list_depth = max(self.list_depth - 1, 0)
        elif tag in self.block_tags or tag in self.heading_tags:
            self._flush_active(tag)

    def handle_data(self, data):
        if self.ignored_depth:
            return
        if self.in_title:
            self.title_parts.append(data)
        elif self.active_tag:
            self.active_parts.append(data)

    def _start_block(self, tag: str) -> None:
        self._flush_active(self.active_tag or tag)
        self.active_tag = tag
        self.active_parts = []

    def _flush_active(self, tag: str | None = None) -> None:
        if not self.active_tag:
            return
        text = BaseParser.normalize_text(" ".join(self.active_parts))
        source_tag = tag or self.active_tag
        if text:
            unit_type = self._unit_type(source_tag)
            section_title = text if unit_type == "heading" else self.current_heading
            source_location = {
                "section": section_title,
                "tag": source_tag,
            }
            if unit_type == "list_item":
                source_location["list_depth"] = self.list_depth
            if unit_type == "table_cell":
                source_location["table_row"] = self.table_row
                source_location["table_column"] = self.table_cell
            self.blocks.append((text, unit_type, section_title, source_location))
            if unit_type == "heading":
                self.current_heading = text
        self.active_tag = None
        self.active_parts = []

    def _unit_type(self, tag: str) -> str:
        if tag in self.heading_tags:
            return "heading"
        if tag == "li":
            return "list_item"
        if tag in self.table_cell_tags:
            return "table_cell"
        return "paragraph"


class HtmlDocumentParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        self.ensure_source_exists(file_path, "html")
        with self.wrap_parse_errors(file_path, "html", (UnicodeDecodeError, OSError)):
            text = file_path.read_text(encoding="utf-8-sig")
            parser = _ReadableHTMLParser()
            parser.feed(text)
            parser.close()
            parser._flush_active()
            units = self.finalize_units(
                [
                    ExtractedTextUnit(
                        text=text,
                        unit_index=index,
                        unit_type=unit_type,
                        section_title=section_title,
                        source_location=source_location,
                    )
                    for index, (
                        text,
                        unit_type,
                        section_title,
                        source_location,
                    ) in enumerate(parser.blocks)
                ],
                file_path,
                "html",
            )
        return self.finalize_result(
            ExtractionResult(document_type="html", units=units, title=parser.title),
            file_path,
        )
