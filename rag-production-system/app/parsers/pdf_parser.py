from pathlib import Path
from dataclasses import dataclass
from io import BytesIO
from difflib import SequenceMatcher
import re
import fitz
import pytesseract
from PIL import Image

from app.parsers.base import BaseParser
from app.schemas.extraction import (
    ExtractedTextUnit,
    ExtractionResult,
)

@dataclass(frozen=True)
class _PdfItem:
    text: str
    page_number: int
    unit_type: str
    bbox: tuple[float, float, float, float]


class PdfParser(BaseParser):
    MIN_MEANINGFUL_IMAGE_AREA_RATIO = 0.01
    MIN_MEANINGFUL_IMAGE_WIDTH = 120
    MIN_MEANINGFUL_IMAGE_HEIGHT = 80

    def parse(self, file_path: Path) -> ExtractionResult:
        self.ensure_source_exists(file_path, "pdf")
        with self.wrap_parse_errors(file_path, "pdf"):
            units, metadata = self._parse_with_pymupdf(file_path)
            units = self.finalize_units(units, file_path, "pdf")

        return self.finalize_result(ExtractionResult(
            document_type="pdf",
            units=units,
            title=metadata.get("title"),
            author=metadata.get("author"),
            metadata={
                "page_count": metadata.get("page_count"),
                "ocr_image_count": metadata.get("ocr_image_count", 0),
                "ocr_page_count": metadata.get("ocr_page_count", 0),
            },
        ), file_path)

    def _parse_with_pymupdf(
        self,
        file_path: Path,
    ) -> tuple[list[ExtractedTextUnit], dict[str, str | int | None]]:

        document = fitz.open(file_path)
        try:
            items: list[_PdfItem] = []
            ocr_image_count = 0
            ocr_page_count = 0

            for page_index, page in enumerate(document):
                page_number = page_index + 1
                page_rect = page.rect
                page_area = max(page_rect.width * page_rect.height, 1)
                page_items: list[_PdfItem] = []
                page_has_native_text = False

                for block in page.get_text("dict").get("blocks", []):
                    bbox = self._bbox(block.get("bbox"))
                    block_type = block.get("type")

                    if block_type == 0:
                        text = self._text_from_block(block)
                        if text:
                            page_has_native_text = True
                            page_items.append(_PdfItem(text, page_number, "paragraph", bbox))
                    elif block_type == 1 and self._is_meaningful_image(block, page_area):
                        text = self._ocr_image_block(block, page).strip()
                        if text and not self._is_duplicate_text(text, [item.text for item in page_items]):
                            ocr_image_count += 1
                            page_items.append(_PdfItem(text, page_number, "image_ocr", bbox))

                if not page_has_native_text and not page_items:
                    text = self._ocr_page(page).strip()
                    if text:
                        ocr_page_count += 1
                        page_items.append(
                            _PdfItem(
                                text,
                                page_number,
                                "image_ocr",
                                tuple(page.rect),
                            )
                        )

                items.extend(page_items)

            items.sort(key=lambda item: (item.page_number, item.bbox[1], item.bbox[0]))
            units = self._items_to_units(items)
            metadata = document.metadata or {}
            return units, {
                "title": metadata.get("title"),
                "author": metadata.get("author"),
                "page_count": document.page_count,
                "ocr_image_count": ocr_image_count,
                "ocr_page_count": ocr_page_count,
            }
        finally:
            document.close()


    @staticmethod
    def _bbox(value) -> tuple[float, float, float, float]:
        if not value:
            return (0.0, 0.0, 0.0, 0.0)
        return tuple(float(coordinate) for coordinate in value)

    @staticmethod
    def _text_from_block(block: dict) -> str:
        lines: list[str] = []
        for line in block.get("lines", []):
            spans = [
                span.get("text", "")
                for span in line.get("spans", [])
                if span.get("text")
            ]
            line_text = "".join(spans).strip()
            if line_text:
                lines.append(line_text)
        return "\n".join(lines).strip()

    def _is_meaningful_image(self, block: dict, page_area: float) -> bool:
        bbox = self._bbox(block.get("bbox"))
        width = max(bbox[2] - bbox[0], 0)
        height = max(bbox[3] - bbox[1], 0)
        area_ratio = (width * height) / page_area
        return (
            area_ratio >= self.MIN_MEANINGFUL_IMAGE_AREA_RATIO
            or (
                width >= self.MIN_MEANINGFUL_IMAGE_WIDTH
                and height >= self.MIN_MEANINGFUL_IMAGE_HEIGHT
            )
        )

    def _ocr_image_block(self, block: dict, page) -> str:

        image_bytes = block.get("image")
        if image_bytes:
            # to avoid saving a temp image to disk
            image = Image.open(BytesIO(image_bytes))
        else:
            bbox = self._bbox(block.get("bbox"))
            clip = fitz.Rect(bbox) if block.get("bbox") else page.rect
            pixmap = page.get_pixmap(clip=clip, matrix=fitz.Matrix(2, 2))
            image = Image.open(BytesIO(pixmap.tobytes("png")))
        return pytesseract.image_to_string(image) or ""

    def _ocr_page(self, page) -> str:
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2))
        image = Image.open(BytesIO(pixmap.tobytes("png")))
        return pytesseract.image_to_string(image) or ""

    def _items_to_units(self, items: list[_PdfItem]) -> list[ExtractedTextUnit]:
        units: list[ExtractedTextUnit] = []
        accepted_texts_by_page: dict[int, list[str]] = {}
        for item in items:
            accepted_texts = accepted_texts_by_page.setdefault(item.page_number, [])
            if self._is_duplicate_text(item.text, accepted_texts):
                continue
            accepted_texts.append(item.text)
            units.append(
                ExtractedTextUnit(
                    text=item.text,
                    unit_index=len(units),
                    page_number=item.page_number,
                    unit_type=item.unit_type,
                )
            )
        return units

    @classmethod
    def _is_duplicate_text(cls, text: str, existing_texts: list[str]) -> bool:
        normalized = cls._normalize_text(text)
        if not normalized:
            return True
        for existing in existing_texts:
            normalized_existing = cls._normalize_text(existing)
            if normalized == normalized_existing:
                return True
            if normalized in normalized_existing or normalized_existing in normalized:
                return True
            if SequenceMatcher(None, normalized, normalized_existing).ratio() >= 0.92:
                return True
        return False

    @staticmethod
    def _normalize_text(text: str) -> str:
        return re.sub(r"\s+", " ", BaseParser.normalize_text(text)).casefold()
