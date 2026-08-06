import json
from pathlib import Path

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class JsonParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            data = json.loads(file_path.read_text(encoding="utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError, OSError) as error:
            raise ParserError(f"Could not read JSON '{file_path.name}': {error}") from error
        items = data if isinstance(data, list) else [data]
        units = [
            ExtractedTextUnit(text=json.dumps(item, ensure_ascii=False, indent=2), unit_index=i, unit_type="json_object")
            for i, item in enumerate(items) if item not in (None, "", [], {})
        ]
        if not units:
            raise EmptyExtractedTextError(f"JSON '{file_path.name}' contains no readable data.")
        return ExtractionResult(document_type="json", units=units, metadata={"root_type": type(data).__name__})
