from pathlib import Path

from app.parsers.registry import get_parser
from app.schemas.extraction import ExtractionResult


def extract_document(file_path: Path) -> ExtractionResult:

    parser = get_parser(file_path)

    return parser.parse(file_path)