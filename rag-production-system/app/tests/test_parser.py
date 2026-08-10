import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import fitz

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.parsers.csv_parser import CsvParser
from app.parsers.docx_parser import DocxParser
from app.parsers.html_parser import HtmlDocumentParser
from app.parsers.markdown_parser import MarkdownParser
from app.parsers.pdf_parser import PdfParser, _PdfItem
from app.parsers.txt_parser import TxtParser
from app.schemas.extraction import ExtractedTextUnit


class ParserContractTests(unittest.TestCase):
    def test_finalize_units_removes_empty_text_and_renumbers(self):
        units = BaseParser.finalize_units(
            [
                ExtractedTextUnit(text="  first\n\nunit  ", unit_index=7),
                ExtractedTextUnit(text="   ", unit_index=8),
                ExtractedTextUnit(text="second\tunit", unit_index=9),
            ],
            Path("sample.txt"),
            "txt",
        )

        self.assertEqual(
            [(unit.text, unit.unit_index) for unit in units],
            [("first\nunit", 0), ("second unit", 1)],
        )

    def test_ensure_source_exists_rejects_missing_file(self):
        with self.assertRaises(ParserError):
            BaseParser.ensure_source_exists(Path("missing.txt"), "txt")

    def test_wrap_parse_errors_converts_unexpected_exceptions(self):
        parser = PdfParser()
        with self.assertRaises(ParserError):
            with parser.wrap_parse_errors(Path("broken.pdf"), "pdf"):
                raise ValueError("boom")


class TxtParserTests(unittest.TestCase):
    def test_utf8_bom_encoding_is_reported(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "notes.txt"
            path.write_bytes("Hello".encode("utf-8-sig"))

            result = TxtParser().parse(path)

        self.assertEqual(result.text, "Hello")
        self.assertEqual(result.metadata["encoding"], "utf-8-sig")

    def test_windows_1252_encoding_is_reported(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "notes.txt"
            path.write_bytes("smart quote \u2019".encode("windows-1252"))

            result = TxtParser().parse(path)

        self.assertEqual(result.text, "smart quote \u2019")
        self.assertEqual(result.metadata["encoding"], "windows-1252")

    def test_text_extraction_is_limited(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "long.txt"
            parser = TxtParser()
            parser.MAX_EXTRACTED_CHARACTERS = 5
            path.write_text("abcdef", encoding="utf-8")

            result = parser.parse(path)

        self.assertEqual(result.text, "abcde")
        self.assertTrue(result.metadata["truncated"])


class MarkdownParserTests(unittest.TestCase):
    def test_markdown_extracts_headings_lists_code_and_front_matter(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "notes.md"
            path.write_text(
                "---\ntitle: Ignored\n---\n"
                "# Guide\n"
                "Intro text\n\n"
                "- First\n"
                "1. Second\n\n"
                "```\n# not a heading\nprint('x')\n```\n",
                encoding="utf-8",
            )

            result = MarkdownParser().parse(path)

        self.assertEqual(
            [(unit.unit_type, unit.text, unit.section_title) for unit in result.units],
            [
                ("heading", "Guide", "Guide"),
                ("paragraph", "Intro text", "Guide"),
                ("list_item", "First", "Guide"),
                ("list_item", "Second", "Guide"),
                ("code", "# not a heading\nprint('x')", "Guide"),
            ],
        )
        self.assertEqual(result.title, "Guide")


class HtmlParserTests(unittest.TestCase):
    def test_html_entities_sections_nested_lists_and_table_cells(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "page.html"
            path.write_text(
                "<html><head><title>A &amp; B</title></head>"
                "<body><nav>Skip me</nav><form>Ignore me</form>"
                "<h1>Section &amp; One</h1><p>Body&nbsp;text</p>"
                "<ul><li>Parent<ul><li>Child</li></ul></li></ul>"
                "<table><tr><th>Name</th><td>Ada</td></tr></table>",
                encoding="utf-8",
            )

            result = HtmlDocumentParser().parse(path)

        self.assertEqual(result.title, "A & B")
        self.assertNotIn("Skip me", result.text)
        self.assertNotIn("Ignore me", result.text)
        self.assertEqual(
            [(unit.unit_type, unit.text, unit.section_title) for unit in result.units],
            [
                ("heading", "Section & One", "Section & One"),
                ("paragraph", "Body text", "Section & One"),
                ("list_item", "Parent", "Section & One"),
                ("list_item", "Child", "Section & One"),
                ("table_cell", "Name", "Section & One"),
                ("table_cell", "Ada", "Section & One"),
            ],
        )
        self.assertEqual(result.units[-1].source_location["table_row"], 1)
        self.assertEqual(result.units[-1].source_location["table_column"], 2)

    def test_malformed_html_still_extracts_readable_text(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "broken.html"
            path.write_text("<h1>Title<p>Loose text", encoding="utf-8")

            result = HtmlDocumentParser().parse(path)

        self.assertEqual(result.units[0].unit_type, "heading")
        self.assertIn("Loose text", result.text)


class CsvParserTests(unittest.TestCase):
    def test_csv_detects_header_and_records_row_provenance(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "people.csv"
            path.write_text("name,role\nAda,Engineer\n", encoding="utf-8")

            result = CsvParser().parse(path)

        self.assertTrue(result.metadata["header_detected"])
        self.assertEqual(result.units[0].text, "name: Ada\nrole: Engineer")
        self.assertEqual(result.units[0].source_location["row"], 2)

    def test_csv_handles_ragged_duplicate_and_empty_columns(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ragged.csv"
            path.write_text("name,name,\nAda,Lovelace,extra\nGrace\n", encoding="utf-8")

            result = CsvParser().parse(path)

        self.assertEqual(
            result.units[0].text,
            "name: Ada\nname_2: Lovelace\ncolumn_3: extra",
        )
        self.assertEqual(result.units[1].text, "name: Grace")

    def test_csv_without_header_uses_synthetic_columns(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "numbers.csv"
            path.write_text("1,2\n3,4\n", encoding="utf-8")

            result = CsvParser().parse(path)

        self.assertFalse(result.metadata["header_detected"])
        self.assertEqual(result.units[0].text, "column_1: 1\ncolumn_2: 2")


class _PdfParser(PdfParser):
    def __init__(self, ocr_results):
        self.ocr_results = iter(ocr_results)
        self.ocr_calls = 0

    def _ocr_page(self, page):
        self.ocr_calls += 1
        return next(self.ocr_results)


class PdfParserTests(unittest.TestCase):
    def test_extracts_native_text_from_real_pdf(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.pdf"
            self._write_pdf(path, ["native text", "second page"])

            result = PdfParser().parse(path)

        self.assertEqual([unit.text for unit in result.units], ["native text", "second page"])
        self.assertEqual([unit.page_number for unit in result.units], [1, 2])
        self.assertEqual(result.metadata["page_count"], 2)

    def test_full_page_ocr_runs_for_scanned_page_without_native_text(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "scanned.pdf"
            self._write_pdf(path, [""])
            parser = _PdfParser(["ocr text"])

            result = parser.parse(path)

        self.assertEqual([unit.text for unit in result.units], ["ocr text"])
        self.assertEqual(result.units[0].unit_type, "image_ocr")
        self.assertEqual(result.metadata["ocr_page_count"], 1)
        self.assertEqual(parser.ocr_calls, 1)

    def test_no_native_or_ocr_text_raises_empty_error(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "empty.pdf"
            self._write_pdf(path, [""])
            parser = _PdfParser([""])

            with self.assertRaises(EmptyExtractedTextError):
                parser.parse(path)

    def test_items_preserve_page_reading_order(self):
        parser = PdfParser()
        units = parser._items_to_units([
            _PdfItem("heading", 1, "paragraph", (10, 20, 100, 40)),
            _PdfItem("body", 1, "paragraph", (10, 60, 100, 80)),
            _PdfItem("next page", 2, "paragraph", (10, 10, 100, 30)),
        ])

        self.assertEqual([unit.text for unit in units], ["heading", "body", "next page"])
        self.assertEqual([unit.unit_index for unit in units], [0, 1, 2])

    def test_duplicate_ocr_text_is_removed(self):
        parser = PdfParser()
        units = parser._items_to_units([
            _PdfItem("Total revenue was 100", 1, "paragraph", (10, 20, 100, 40)),
            _PdfItem(" total   revenue was 100 ", 1, "image_ocr", (10, 45, 100, 85)),
        ])

        self.assertEqual([unit.text for unit in units], ["Total revenue was 100"])

    def test_duplicate_text_is_removed_only_within_same_page(self):
        parser = PdfParser()
        units = parser._items_to_units([
            _PdfItem("Repeated heading", 1, "paragraph", (10, 20, 100, 40)),
            _PdfItem(" repeated   heading ", 1, "image_ocr", (10, 45, 100, 85)),
            _PdfItem("Repeated heading", 2, "paragraph", (10, 20, 100, 40)),
        ])

        self.assertEqual(
            [(unit.text, unit.page_number) for unit in units],
            [("Repeated heading", 1), ("Repeated heading", 2)],
        )

    @staticmethod
    def _write_pdf(path: Path, page_texts: list[str]) -> None:
        document = fitz.open()
        for text in page_texts:
            page = document.new_page()
            if text:
                page.insert_text((72, 72), text)
        document.save(path)
        document.close()


class _DocxParser(DocxParser):
    def _ocr_image(self, image_bytes):
        return "Image OCR text"


class DocxParserTests(unittest.TestCase):
    def test_docx_preserves_structures_and_metadata(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.docx"
            self._write_docx(path)

            result = _DocxParser().parse(path)

        self.assertEqual(result.title, "Sample Title")
        self.assertEqual(result.author, "Sample Author")
        self.assertEqual(
            [(unit.unit_type, unit.text, unit.section_title) for unit in result.units],
            [
                ("heading", "Section One", "Section One"),
                ("paragraph", "Hello world", "Section One"),
                ("image_ocr", "Image OCR text", "Section One"),
                ("table_row", "Name | Score", "Section One"),
                ("table_row", "Name: Ada | Score: 10", "Section One"),
                ("paragraph", "Text box copy", "Section One"),
                ("header", "Header copy", None),
                ("footer", "Footer copy", None),
                ("footnote", "Footnote copy", None),
            ],
        )
        self.assertEqual(result.metadata["image_ocr_unit_count"], 1)
        self.assertEqual(result.metadata["header_footer_unit_count"], 2)
        self.assertEqual(result.metadata["footnote_unit_count"], 1)

    def test_empty_docx_raises_empty_error(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "empty.docx"
            with ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", self._document_xml(""))

            with self.assertRaises(EmptyExtractedTextError):
                DocxParser().parse(path)

    @staticmethod
    def _write_docx(path: Path) -> None:
        document_body = """
        <w:p>
          <w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
          <w:r><w:t>Section One</w:t></w:r>
        </w:p>
        <w:p>
          <w:r><w:t xml:space="preserve">Hello </w:t></w:r>
          <w:r><w:t>world</w:t></w:r>
          <w:r><w:drawing><a:blip r:embed="rId5"/></w:drawing></w:r>
        </w:p>
        <w:tbl>
          <w:tr><w:tc><w:p><w:r><w:t>Name</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Score</w:t></w:r></w:p></w:tc></w:tr>
          <w:tr><w:tc><w:p><w:r><w:t>Ada</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>10</w:t></w:r></w:p></w:tc></w:tr>
        </w:tbl>
        <w:p>
          <w:r><w:txbxContent><w:p><w:r><w:t>Text box copy</w:t></w:r></w:p></w:txbxContent></w:r>
        </w:p>
        """
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", DocxParserTests._document_xml(document_body))
            archive.writestr(
                "word/_rels/document.xml.rels",
                """
                <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                  <Relationship Id="rId5" Target="media/image1.png"/>
                </Relationships>
                """,
            )
            archive.writestr("word/media/image1.png", b"not a real image in this test")
            archive.writestr(
                "word/header1.xml",
                DocxParserTests._part_xml("<w:p><w:r><w:t>Header copy</w:t></w:r></w:p>"),
            )
            archive.writestr(
                "word/footer1.xml",
                DocxParserTests._part_xml("<w:p><w:r><w:t>Footer copy</w:t></w:r></w:p>"),
            )
            archive.writestr(
                "word/footnotes.xml",
                """
                <w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                  <w:footnote w:id="1"><w:p><w:r><w:t>Footnote copy</w:t></w:r></w:p></w:footnote>
                </w:footnotes>
                """,
            )
            archive.writestr(
                "docProps/core.xml",
                """
                <cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
                  xmlns:dc="http://purl.org/dc/elements/1.1/">
                  <dc:title>Sample Title</dc:title>
                  <dc:creator>Sample Author</dc:creator>
                </cp:coreProperties>
                """,
            )

    @staticmethod
    def _document_xml(body: str) -> str:
        return f"""
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
          xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
          xmlns:xml="http://www.w3.org/XML/1998/namespace">
          <w:body>{body}</w:body>
        </w:document>
        """

    @staticmethod
    def _part_xml(body: str) -> str:
        return f"""
        <w:part xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          {body}
        </w:part>
        """


if __name__ == "__main__": unittest.main()
