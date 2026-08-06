import csv
from pathlib import Path

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class CsvParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            with file_path.open(encoding="utf-8-sig", newline="") as source:
                rows = list(csv.reader(source))
        except (UnicodeDecodeError, csv.Error, OSError) as error:
            raise ParserError(f"Could not read CSV '{file_path.name}'.") from error
        rows = [row for row in rows if any(cell.strip() for cell in row)]
        if not rows:
            raise EmptyExtractedTextError(f"CSV '{file_path.name}' contains no readable data.")
        header, *records = rows
        units = []
        for index, row in enumerate(records or [header]):
            if records:
                text = "\n".join(
                    f"{column or f'column_{i + 1}'}: {value}"
                    for i, value in enumerate(row) if value.strip()
                    for column in [header[i] if i < len(header) else ""]
                )
            else:
                text = ", ".join(row)
            if text.strip():
                units.append(ExtractedTextUnit(text=text, unit_index=len(units), unit_type="table_row"))
        return ExtractionResult(document_type="csv", units=units, metadata={"row_count": len(records), "column_count": len(header)})
