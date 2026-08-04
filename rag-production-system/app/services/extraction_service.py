from pathlib import Path

from app.parsers.registry import get_parser
from app.schemas.extraction import ExtractionResult


def extract_document(file_path: Path) -> ExtractionResult:
    """Select the correct parser and return its standardized result."""

    parser = get_parser(file_path)

    return parser.parse(file_path)