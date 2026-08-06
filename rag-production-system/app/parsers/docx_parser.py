from pathlib import Path
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocxParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            with ZipFile(file_path) as archive:
                root = ElementTree.fromstring(archive.read("word/document.xml"))
        except (BadZipFile, KeyError, ElementTree.ParseError, OSError) as error:
            raise ParserError(f"Could not read DOCX '{file_path.name}'.") from error

        units = []
        body = root.find(f"{W}body")
        for element in list(body) if body is not None else []:
            if element.tag not in {f"{W}p", f"{W}tbl"}:
                continue
            text = " ".join(t.text or "" for t in element.iter(f"{W}t")).strip()
            if text:
                units.append(ExtractedTextUnit(
                    text=text, unit_index=len(units),
                    unit_type="table" if element.tag == f"{W}tbl" else "paragraph",
                ))
        if not units:
            raise EmptyExtractedTextError(f"DOCX '{file_path.name}' contains no readable text.")
        return ExtractionResult(document_type="docx", units=units)
