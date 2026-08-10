from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree

from app.parsers.base import BaseParser, EmptyExtractedTextError, ParserError
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
DC = "{http://purl.org/dc/elements/1.1/}"
CP = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


class DocxParser(BaseParser):
    def parse(self, file_path: Path) -> ExtractionResult:
        try:
            with ZipFile(file_path) as archive:
                document_root = self._read_xml(archive, "word/document.xml")
                relationships = self._read_relationships(
                    archive,
                    "word/_rels/document.xml.rels",
                )
                metadata = self._read_core_metadata(archive)
                units = self._extract_part(
                    archive,
                    document_root,
                    relationships,
                    source="body",
                )
                units.extend(self._extract_named_parts(archive, "header"))
                units.extend(self._extract_named_parts(archive, "footer"))
                units.extend(self._extract_footnotes(archive))
        except (BadZipFile, KeyError, ElementTree.ParseError, OSError) as error:
            raise ParserError(f"Could not read DOCX '{file_path.name}'.") from error

        units = self._renumber_units([unit for unit in units if unit.text.strip()])
        if not units:
            raise EmptyExtractedTextError(
                f"DOCX '{file_path.name}' contains no readable text."
            )

        return ExtractionResult(
            document_type="docx",
            units=units,
            title=metadata.get("title"),
            author=metadata.get("author"),
            metadata={
                "header_footer_unit_count": sum(
                    1 for unit in units if unit.unit_type in {"header", "footer"}
                ),
                "footnote_unit_count": sum(
                    1 for unit in units if unit.unit_type == "footnote"
                ),
                "image_ocr_unit_count": sum(
                    1 for unit in units if unit.unit_type == "image_ocr"
                ),
            },
        )

    def _extract_named_parts(
        self,
        archive: ZipFile,
        part_kind: str,
    ) -> list[ExtractedTextUnit]:
        units: list[ExtractedTextUnit] = []
        prefix = f"word/{part_kind}"
        suffix = ".xml"

        for name in sorted(archive.namelist()):
            if not name.startswith(prefix) or not name.endswith(suffix):
                continue
            root = self._read_xml(archive, name)
            rels_name = f"word/_rels/{Path(name).name}.rels"
            relationships = self._read_relationships(archive, rels_name)
            units.extend(
                self._extract_part(
                    archive,
                    root,
                    relationships,
                    source=part_kind,
                )
            )
        return units

    def _extract_footnotes(self, archive: ZipFile) -> list[ExtractedTextUnit]:
        if "word/footnotes.xml" not in archive.namelist():
            return []

        root = self._read_xml(archive, "word/footnotes.xml")
        relationships = self._read_relationships(
            archive,
            "word/_rels/footnotes.xml.rels",
        )
        units: list[ExtractedTextUnit] = []
        for footnote in root.findall(f"{W}footnote"):
            footnote_type = footnote.attrib.get(f"{W}type")
            if footnote_type in {"separator", "continuationSeparator"}:
                continue
            units.extend(
                self._extract_part(
                    archive,
                    footnote,
                    relationships,
                    source="footnote",
                )
            )
        return units

    def _extract_part(
        self,
        archive: ZipFile,
        root: ElementTree.Element,
        relationships: dict[str, str],
        source: str,
    ) -> list[ExtractedTextUnit]:
        units: list[ExtractedTextUnit] = []
        current_heading: str | None = None

        for element in self._iter_blocks(root):
            if element.tag == f"{W}p":
                style = self._paragraph_style(element)
                text = self._paragraph_text(element)
                unit_type = self._paragraph_unit_type(style, source)
                section_title = current_heading

                if text:
                    if unit_type == "heading":
                        current_heading = text
                        section_title = text
                    units.append(
                        ExtractedTextUnit(
                            text=text,
                            unit_index=0,
                            section_title=section_title,
                            unit_type=unit_type,
                        )
                    )

                for image_text in self._ocr_paragraph_images(
                    archive,
                    element,
                    relationships,
                ):
                    units.append(
                        ExtractedTextUnit(
                            text=image_text,
                            unit_index=0,
                            section_title=current_heading,
                            unit_type="image_ocr",
                        )
                    )

            elif element.tag == f"{W}tbl":
                units.extend(self._table_units(element, current_heading))

        return units

    def _iter_blocks(self, root: ElementTree.Element):
        body = root.find(f"{W}body")
        container = body if body is not None else root
        for child in list(container):
            if child.tag in {f"{W}p", f"{W}tbl"}:
                yield child
            for text_box in child.iter(f"{W}txbxContent"):
                yield from self._iter_blocks(text_box)

    def _table_units(
        self,
        table: ElementTree.Element,
        section_title: str | None,
    ) -> list[ExtractedTextUnit]:
        rows = [
            [self._cell_text(cell) for cell in row.findall(f"{W}tc")]
            for row in table.findall(f"{W}tr")
        ]
        rows = [row for row in rows if any(cell for cell in row)]
        if not rows:
            return []

        header = rows[0]
        units: list[ExtractedTextUnit] = []
        for row_index, row in enumerate(rows):
            if row_index == 0:
                text = " | ".join(row)
            else:
                text = " | ".join(
                    f"{header[index] or f'Column {index + 1}'}: {cell}"
                    for index, cell in enumerate(row)
                    if cell
                )
            if text:
                units.append(
                    ExtractedTextUnit(
                        text=text,
                        unit_index=0,
                        section_title=section_title,
                        unit_type="table_row",
                    )
                )
        return units

    def _ocr_paragraph_images(
        self,
        archive: ZipFile,
        paragraph: ElementTree.Element,
        relationships: dict[str, str],
    ) -> list[str]:
        image_texts: list[str] = []
        for blip in paragraph.iter(f"{A}blip"):
            relationship_id = blip.attrib.get(f"{R}embed")
            target = relationships.get(relationship_id or "")
            if not target:
                continue
            image_path = self._word_part_path(target)
            if image_path not in archive.namelist():
                continue
            text = self._ocr_image(archive.read(image_path))
            if text:
                image_texts.append(text)
        return image_texts

    @staticmethod
    def _ocr_image(image_bytes: bytes) -> str:
        import pytesseract
        from PIL import Image

        image = Image.open(BytesIO(image_bytes))
        return (pytesseract.image_to_string(image) or "").strip()

    @classmethod
    def _paragraph_text(cls, paragraph: ElementTree.Element) -> str:
        parts: list[str] = []

        def collect(node: ElementTree.Element) -> None:
            if node.tag == f"{W}txbxContent":
                return
            if node.tag == f"{W}t":
                text = node.text or ""
                if node.attrib.get(XML_SPACE) != "preserve":
                    text = text.strip()
                parts.append(text)
            elif node.tag == f"{W}tab":
                parts.append("\t")
            elif node.tag in {f"{W}br", f"{W}cr"}:
                parts.append("\n")
            for child in list(node):
                collect(child)

        collect(paragraph)
        return cls._clean_text("".join(parts))

    @classmethod
    def _cell_text(cls, cell: ElementTree.Element) -> str:
        paragraphs = [
            cls._paragraph_text(paragraph)
            for paragraph in cell.findall(f"{W}p")
        ]
        return cls._clean_text(" ".join(text for text in paragraphs if text))

    @staticmethod
    def _paragraph_style(paragraph: ElementTree.Element) -> str | None:
        style = paragraph.find(f"{W}pPr/{W}pStyle")
        if style is None:
            return None
        return style.attrib.get(f"{W}val")

    @staticmethod
    def _paragraph_unit_type(style: str | None, source: str) -> str:
        if source in {"header", "footer", "footnote"}:
            return source
        if not style:
            return "paragraph"
        normalized = style.replace(" ", "").casefold()
        if normalized.startswith("heading") or normalized in {"title", "subtitle"}:
            return "heading"
        return "paragraph"

    @staticmethod
    def _read_xml(archive: ZipFile, name: str) -> ElementTree.Element:
        return ElementTree.fromstring(archive.read(name))

    @classmethod
    def _read_relationships(cls, archive: ZipFile, name: str) -> dict[str, str]:
        if name not in archive.namelist():
            return {}
        root = cls._read_xml(archive, name)
        return {
            relationship.attrib.get("Id", ""): relationship.attrib.get("Target", "")
            for relationship in root.findall(f"{REL}Relationship")
        }

    @classmethod
    def _read_core_metadata(cls, archive: ZipFile) -> dict[str, str | None]:
        if "docProps/core.xml" not in archive.namelist():
            return {"title": None, "author": None}
        root = cls._read_xml(archive, "docProps/core.xml")
        title = root.findtext(f"{DC}title")
        author = root.findtext(f"{DC}creator") or root.findtext(f"{CP}lastModifiedBy")
        return {"title": title, "author": author}

    @staticmethod
    def _word_part_path(target: str) -> str:
        if target.startswith("/"):
            return target.lstrip("/")
        if target.startswith("word/"):
            return target
        return f"word/{target}"

    @staticmethod
    def _clean_text(text: str) -> str:
        lines = [" ".join(line.split()) for line in text.splitlines()]
        return "\n".join(line for line in lines if line).strip()

    @staticmethod
    def _renumber_units(units: list[ExtractedTextUnit]) -> list[ExtractedTextUnit]:
        return [
            unit.model_copy(update={"unit_index": index})
            for index, unit in enumerate(units)
        ]
