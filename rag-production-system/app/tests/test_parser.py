import unittest
from pathlib import Path

from app.parsers.base import EmptyExtractedTextError
from app.parsers.pdf_parser import PdfParser


class _Page:
    def __init__(self, text): self.text = text
    def extract_text(self): return self.text


class _Reader:
    metadata = {}
    def __init__(self, pages): self.pages = pages


class _PdfParser(PdfParser):
    def __init__(self, pages, ocr_results):
        self.reader = _Reader(pages)
        self.ocr_results = iter(ocr_results)
        self.ocr_calls = 0

    def _open_reader(self, file_path): return self.reader
    def _ocr_page(self, file_path, page_index):
        self.ocr_calls += 1
        return next(self.ocr_results)


class PdfParserTests(unittest.TestCase):
    def test_ocr_runs_only_for_pages_without_text(self):
        parser = _PdfParser([_Page("native text"), _Page(""), _Page(None)], ["ocr text", ""])
        result = parser.parse(Path("sample.pdf"))
        self.assertEqual([unit.text for unit in result.units], ["native text", "ocr text"])
        self.assertEqual([unit.page_number for unit in result.units], [1, 2])
        self.assertEqual(parser.ocr_calls, 2)

    def test_no_native_or_ocr_text_raises_empty_error(self):
        parser = _PdfParser([_Page(""), _Page(None)], ["", "  "])
        with self.assertRaises(EmptyExtractedTextError):
            parser.parse(Path("empty.pdf"))


if __name__ == "__main__": unittest.main()
