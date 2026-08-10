import csv
from pathlib import Path

from app.parsers.base import BaseParser
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class CsvParser(BaseParser):
    MAX_ROWS = 50_000
    MAX_COLUMNS = 200

    def parse(self, file_path: Path) -> ExtractionResult:
        self.ensure_source_exists(file_path, "csv")
        with self.wrap_parse_errors(file_path, "csv", (UnicodeDecodeError, csv.Error, OSError)):
            sample = file_path.read_text(encoding="utf-8-sig")
            dialect = self._detect_dialect(sample)
            header_detected = self._detect_header(sample, dialect)
            rows = self._read_rows(file_path, dialect)
            rows = [
                (row_number, row)
                for row_number, row in rows
                if any(cell.strip() for cell in row)
            ]
            limited_rows = rows[: self.MAX_ROWS]

            if not limited_rows:
                units = self.finalize_units([], file_path, "csv")
                return self.finalize_result(ExtractionResult(
                    document_type="csv",
                    units=units,
                    metadata={
                        "physical_row_count": 0,
                        "data_row_count": 0,
                        "column_count": 0,
                        "header_detected": header_detected,
                        "truncated": False,
                    },
                ), file_path)

            if header_detected:
                header_row_number, header = limited_rows[0]
                data_rows = limited_rows[1:]
            else:
                header_row_number = None
                header = []
                data_rows = limited_rows

            max_width = max(len(row) for _, row in limited_rows)
            columns = self._column_names(header, max_width)
            units = [
                ExtractedTextUnit(
                    text=self._row_text(row, columns),
                    unit_index=index,
                    unit_type="table_row",
                    source_location={"row": row_number},
                )
                for index, (row_number, row) in enumerate(data_rows)
            ]
            if header_detected and not data_rows:
                units.append(
                    ExtractedTextUnit(
                        text=", ".join(columns[: len(header)]),
                        unit_index=0,
                        unit_type="table_row",
                        source_location={"row": header_row_number, "role": "header"},
                    )
                )
            units = self.finalize_units(units, file_path, "csv")

        return self.finalize_result(ExtractionResult(
            document_type="csv",
            units=units,
            metadata={
                "physical_row_count": len(rows),
                "data_row_count": len(data_rows),
                "column_count": min(max_width, self.MAX_COLUMNS),
                "header_detected": header_detected,
                "truncated": len(rows) > self.MAX_ROWS,
                "max_rows": self.MAX_ROWS,
                "max_columns": self.MAX_COLUMNS,
            },
        ), file_path)

    @staticmethod
    def _detect_dialect(sample: str) -> csv.Dialect:
        try:
            return csv.Sniffer().sniff(sample[:4096])
        except csv.Error:
            return csv.excel

    @staticmethod
    def _detect_header(sample: str, dialect: csv.Dialect) -> bool:
        try:
            if csv.Sniffer().has_header(sample[:4096]):
                return True
        except csv.Error:
            pass
        try:
            rows = [
                row
                for row in csv.reader(sample.splitlines(), dialect)
                if any(cell.strip() for cell in row)
            ]
        except csv.Error:
            return False
        if len(rows) < 2:
            return False
        first_row = [cell.strip() for cell in rows[0]]
        non_empty = [cell for cell in first_row if cell]
        has_duplicate_names = len(set(non_empty)) < len(non_empty)
        has_blank_names = len(non_empty) < len(first_row)
        return bool(non_empty and (has_duplicate_names or has_blank_names))

    @staticmethod
    def _read_rows(
        file_path: Path,
        dialect: csv.Dialect,
    ) -> list[tuple[int, list[str]]]:
        with file_path.open(encoding="utf-8-sig", newline="") as source:
            return [
                (row_number, row)
                for row_number, row in enumerate(csv.reader(source, dialect), start=1)
            ]

    @classmethod
    def _column_names(cls, header: list[str], width: int) -> list[str]:
        seen: dict[str, int] = {}
        columns: list[str] = []
        for index in range(min(width, cls.MAX_COLUMNS)):
            raw_name = header[index].strip() if index < len(header) else ""
            base_name = raw_name or f"column_{index + 1}"
            count = seen.get(base_name, 0) + 1
            seen[base_name] = count
            columns.append(base_name if count == 1 else f"{base_name}_{count}")
        return columns

    @classmethod
    def _row_text(cls, row: list[str], columns: list[str]) -> str:
        cells = row[: cls.MAX_COLUMNS]
        return "\n".join(
            f"{columns[index]}: {value}"
            for index, value in enumerate(cells)
            if value.strip()
        )
