from abc import ABC, abstractmethod
from pathlib import Path

from app.schemas.extraction import ExtractionResult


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
        """Extract normalized text units and metadata from ``file_path``."""
        raise NotImplementedError