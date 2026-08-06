from pathlib import Path

from app.parsers.base import BaseParser, UnsupportedParserError
from app.parsers.markdown_parser import MarkdownParser
from app.parsers.txt_parser import TxtParser
from app.parsers.pdf_parser import PdfParser
from app.parsers.docx_parser import DocxParser
from app.parsers.html_parser import HtmlDocumentParser
from app.parsers.csv_parser import CsvParser
from app.parsers.json_parser import JsonParser


PARSER_REGISTRY: dict[str, type[BaseParser]] = {
    ".txt": TxtParser,
    ".md": MarkdownParser,
    ".markdown": MarkdownParser,
    ".pdf": PdfParser,
    ".docx": DocxParser,
    ".html": HtmlDocumentParser,
    ".htm": HtmlDocumentParser,
    ".csv": CsvParser,
    ".json": JsonParser,
}


def get_parser(file_path: Path) -> BaseParser:
    extension = file_path.suffix.lower()
    parser_class = PARSER_REGISTRY.get(extension)

    if parser_class is None:
        raise UnsupportedParserError(
            f"No parser is registered for extension '{extension}'."
        )

    return parser_class()
