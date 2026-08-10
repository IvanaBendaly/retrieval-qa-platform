import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from app.parsers.base import EmptyExtractedTextError
from app.parsers.docx_parser import DocxParser
from app.parsers.pdf_parser import PdfParser, _PdfItem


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
