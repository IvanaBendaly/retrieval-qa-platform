import json
from pathlib import Path

from app.parsers.base import BaseParser
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class JsonParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        self.ensure_source_exists(file_path, "json")
        with self.wrap_parse_errors(
            file_path,
            "json",
            (UnicodeDecodeError, json.JSONDecodeError, OSError),
        ):
            data = json.loads(file_path.read_text(encoding="utf-8-sig"))
            items = data if isinstance(data, list) else [data]
            units = self.finalize_units(
                [
                    ExtractedTextUnit(
                        text=json.dumps(item, ensure_ascii=False, indent=2),
                        unit_index=i,
                        unit_type="json_object",
                    )
                    for i, item in enumerate(items)
                    if item not in (None, "", [], {})
                ],
                file_path,
                "json",
            )
        return self.finalize_result(ExtractionResult(
            document_type="json",
            units=units,
            metadata={"root_type": type(data).__name__},
        ), file_path)
