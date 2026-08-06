from html.parser import HTMLParser
from pathlib import Path

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class _ReadableHTMLParser(HTMLParser):
    block_tags = {"p", "div", "article", "section", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}
    ignored_tags = {"script", "style", "noscript", "svg", "nav", "footer"}

    def __init__(self):
        super().__init__()
        self.ignored = 0
        self.current = []
        self.blocks = []
        self.title = None
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.ignored_tags:
            self.ignored += 1
        if tag == "title": self.in_title = True
        if tag in self.block_tags: self._flush()

    def handle_endtag(self, tag):
        if tag in self.block_tags: self._flush(tag)
        if tag in self.ignored_tags and self.ignored: self.ignored -= 1
        if tag == "title": self.in_title = False

    def handle_data(self, data):
        if self.ignored: return
        if self.in_title: self.title = (self.title or "") + data.strip()
        else: self.current.append(data)

    def _flush(self, tag="p"):
        text = " ".join(" ".join(self.current).split())
        if text: self.blocks.append((text, "list" if tag == "li" else "heading" if tag.startswith("h") else "paragraph"))
        self.current = []


class HtmlDocumentParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        try: text = file_path.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError) as error: raise ParserError(f"Could not read HTML '{file_path.name}'.") from error
        parser = _ReadableHTMLParser()
        parser.feed(text); parser._flush()
        units = [ExtractedTextUnit(text=t, unit_index=i, unit_type=k) for i, (t, k) in enumerate(parser.blocks)]
        if not units: raise EmptyExtractedTextError(f"HTML '{file_path.name}' contains no readable text.")
        return ExtractionResult(document_type="html", units=units, title=parser.title)
