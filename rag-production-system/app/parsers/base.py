from abc import ABC, abstractmethod
from contextlib import contextmanager
from pathlib import Path
from collections.abc import Iterator

from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class ParserError(Exception):
    """Base error raised when a document cannot be parsed."""


class EmptyExtractedTextError(ParserError):
    """Raised when parsing succeeds but produces no useful text."""


class UnsupportedParserError(ParserError):
    """Raised when no parser is registered for a file extension."""


class BaseParser(ABC):
    """Contract implemented by every format-specific document parser."""

    @abstractmethod
    def parse(self, file_path: Path) -> ExtractionResult:
        raise NotImplementedError

    @staticmethod
    def ensure_source_exists(file_path: Path, document_type: str) -> None:
        if not file_path.is_file():
            raise ParserError(
                f"{document_type.upper()} '{file_path.name}' does not exist."
            )

    @staticmethod
    def normalize_text(text: str) -> str:
        lines = [" ".join(line.split()) for line in text.splitlines()]
        return "\n".join(line for line in lines if line).strip()

    @classmethod
    def non_empty_units(
        cls,
        units: list[ExtractedTextUnit],
    ) -> list[ExtractedTextUnit]:
        return [
            unit.model_copy(update={"text": cleaned_text})
            for unit in units
            for cleaned_text in [cls.normalize_text(unit.text)]
            if cleaned_text
        ]

    @staticmethod
    def renumber_units(
        units: list[ExtractedTextUnit],
    ) -> list[ExtractedTextUnit]:
        return [
            unit.model_copy(update={"unit_index": index})
            for index, unit in enumerate(units)
        ]

    @classmethod
    def finalize_result(
        cls,
        result: ExtractionResult,
        file_path: Path,
    ) -> ExtractionResult:
        units = cls.finalize_units(
            result.units,
            file_path,
            result.document_type,
        )
        return result.model_copy(update={"units": units})

    @classmethod
    def finalize_units(
        cls,
        units: list[ExtractedTextUnit],
        file_path: Path,
        document_type: str,
    ) -> list[ExtractedTextUnit]:
        units = cls.renumber_units(cls.non_empty_units(units))
        if not units:
            raise EmptyExtractedTextError(
                f"{document_type.upper()} '{file_path.name}' contains no readable text."
            )

        expected_indexes = list(range(len(units)))
        actual_indexes = [unit.unit_index for unit in units]
        if actual_indexes != expected_indexes:
            raise ParserError(
                f"{document_type.upper()} '{file_path.name}' produced non-consecutive units."
            )

        return units

    @contextmanager
    def wrap_parse_errors(
        self,
        file_path: Path,
        document_type: str,
        handled_errors: tuple[type[Exception], ...] = (),
    ) -> Iterator[None]:
        try:
            yield
        except ParserError:
            raise
        except handled_errors as error:
            raise ParserError(
                f"Could not read {document_type.upper()} '{file_path.name}'."
            ) from error
        except Exception as error:
            raise ParserError(
                f"Could not extract {document_type.upper()} '{file_path.name}': {error}"
            ) from error
