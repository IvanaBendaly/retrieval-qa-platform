from pathlib import Path

from app.parsers.base import BaseParser, UnsupportedParserError
from app.parsers.markdown_parser import MarkdownParser
from app.parsers.txt_parser import TxtParser


PARSER_REGISTRY: dict[str, type[BaseParser]] = {
    ".txt": TxtParser,
    ".md": MarkdownParser,
}


def get_parser(file_path: Path) -> BaseParser:
    extension = file_path.suffix.lower()
    parser_class = PARSER_REGISTRY.get(extension)

    if parser_class is None:
        raise UnsupportedParserError(
            f"No parser is registered for extension '{extension}'."
        )

    return parser_class()