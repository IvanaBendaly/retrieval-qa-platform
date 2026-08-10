import re
import math
from dataclasses import dataclass
from typing import Protocol

import tiktoken

from app.schemas.chunking import ChunkingConfig, TextChunk
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult, SourceLocationValue


DEFAULT_CHUNKING_CONFIG = ChunkingConfig()

PARAGRAPH_SPLIT = re.compile(r"\n\s*\n+")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?\u3002\uff01\uff1f])\s+")
PUNCTUATION_SPLIT = re.compile(r"(?<=[,;:\uff0c\uff1b\u3001])\s+")


@dataclass(frozen=True)
class _ChunkPiece:
    text: str
    token_count: int
    source_unit_ids: list[int]
    page_number: int | None
    section_title: str | None
    section_path: list[str]
    source_location: dict[str, SourceLocationValue]
    unit_type: str
    document_category: str
    parent_id: str | None = None
    question: str | None = None
    original_text: str | None = None
    embedding_text: str | None = None
    metadata: dict | None = None


class TokenChunker:
    def __init__(self, config: ChunkingConfig | None = None):
        self.config = config or DEFAULT_CHUNKING_CONFIG
        self.encoding = tiktoken.encoding_for_model(
            self.config.tokenizer_model_name
        )

    def chunk(self, extraction: ExtractionResult) -> list[TextChunk]:
        pieces = [
            piece
            for unit in extraction.units
            for piece in self._split_unit(unit)
        ]
        if not pieces:
            return []

        chunks: list[TextChunk] = []
        current: list[_ChunkPiece] = []

        for piece in pieces:
            candidate_text = self._join_piece_texts([*current, piece])
            candidate_tokens = self.count_tokens(candidate_text)
            should_flush = bool(current) and (
                candidate_tokens > self.config.max_token_count
                or self.count_tokens(self._join_piece_texts(current))
                >= self.config.target_token_count
            )
            if should_flush:
                chunks.append(self._build_chunk(current, len(chunks)))
                current = self._overlap_seed(chunks[-1])
                if self.count_tokens(self._join_piece_texts([*current, piece])) > self.config.max_token_count:
                    current = []

            current.append(piece)

        if current:
            chunks.append(self._build_chunk(current, len(chunks)))

        return chunks

    def count_tokens(self, text: str) -> int:
        return len(self.encoding.encode(text))

    def _split_unit(self, unit: ExtractedTextUnit) -> list[_ChunkPiece]:
        text = unit.text.strip()
        if not text:
            return []
        return [
            _ChunkPiece(
                text=segment,
                token_count=self.count_tokens(segment),
                source_unit_ids=[unit.unit_index],
                page_number=unit.page_number,
                section_title=unit.section_title,
                section_path=self._unit_section_path(unit),
                source_location=unit.source_location,
                unit_type=unit.unit_type,
                document_category="general",
            )
            for segment in self._split_text(text)
            if segment.strip()
        ]

    def _split_text(self, text: str) -> list[str]:
        if self.count_tokens(text) <= self.config.max_token_count:
            return [text.strip()]

        for splitter in (PARAGRAPH_SPLIT, SENTENCE_SPLIT, PUNCTUATION_SPLIT):
            parts = [part.strip() for part in splitter.split(text) if part.strip()]
            if len(parts) <= 1:
                continue
            packed = self._pack_text_parts(parts)
            if packed and all(self.count_tokens(part) <= self.config.max_token_count for part in packed):
                return packed

        return self._split_at_token_boundary(text)

    def _pack_text_parts(self, parts: list[str]) -> list[str]:
        packed: list[str] = []
        current: list[str] = []
        for part in parts:
            if self.count_tokens(part) > self.config.max_token_count:
                split_part = self._split_text(part)
            else:
                split_part = [part]
            for candidate_part in split_part:
                candidate = "\n\n".join([*current, candidate_part]).strip()
                if current and self.count_tokens(candidate) > self.config.max_token_count:
                    packed.append("\n\n".join(current).strip())
                    current = [candidate_part]
                else:
                    current.append(candidate_part)
        if current:
            packed.append("\n\n".join(current).strip())
        return packed

    def _split_at_token_boundary(self, text: str) -> list[str]:
        token_ids = self.encoding.encode(text)
        return [
            self.encoding.decode(token_ids[index:index + self.config.max_token_count]).strip()
            for index in range(0, len(token_ids), self.config.max_token_count)
            if self.encoding.decode(token_ids[index:index + self.config.max_token_count]).strip()
        ]

    def _build_chunk(
        self,
        pieces: list[_ChunkPiece],
        chunk_index: int,
    ) -> TextChunk:
        text = self._join_piece_texts(pieces)
        token_count = self.count_tokens(text)
        if token_count > self.config.max_token_count:
            raise ValueError("Chunk exceeds configured maximum token count.")
        return TextChunk(
            text=text,
            chunk_index=chunk_index,
            token_count=token_count,
            source_unit_ids=self._unique(
                source_unit_id
                for piece in pieces
                for source_unit_id in piece.source_unit_ids
            ),
            page_numbers=self._unique(
                piece.page_number for piece in pieces if piece.page_number is not None
            ),
            section_titles=self._unique(
                piece.section_title for piece in pieces if piece.section_title
            ),
            section_path=self._longest_section_path(pieces),
            source_locations=[
                piece.source_location
                for piece in pieces
                if piece.source_location
            ],
            unit_type=self._chunk_unit_type(pieces),
            document_category=self._chunk_document_category(pieces),
            parent_id=next((piece.parent_id for piece in pieces if piece.parent_id), None),
            question=next((piece.question for piece in pieces if piece.question), None),
            original_text=next((piece.original_text for piece in pieces if piece.original_text), text),
            embedding_text=next((piece.embedding_text for piece in pieces if piece.embedding_text), text),
            metadata=self._chunk_metadata(pieces),
            chunking_strategy=self.config.strategy,
            chunking_strategy_version=self.config.strategy_version,
            tokenizer_model_name=self.config.tokenizer_model_name,
        )

    def _overlap_seed(self, previous_chunk: TextChunk) -> list[_ChunkPiece]:
        if self.config.overlap_token_count <= 0:
            return []
        token_ids = self.encoding.encode(previous_chunk.text)
        overlap_ids = token_ids[-self.config.overlap_token_count:]
        text = self.encoding.decode(overlap_ids).strip()
        if not text:
            return []
        return [
            _ChunkPiece(
                text=text,
                token_count=len(overlap_ids),
                source_unit_ids=[previous_chunk.source_unit_ids[-1]],
                page_number=previous_chunk.page_numbers[-1] if previous_chunk.page_numbers else None,
                section_title=previous_chunk.section_titles[-1] if previous_chunk.section_titles else None,
                section_path=previous_chunk.section_path,
                source_location=previous_chunk.source_locations[-1]
                if previous_chunk.source_locations
                else {},
                unit_type=previous_chunk.unit_type,
                document_category=previous_chunk.document_category,
                parent_id=previous_chunk.parent_id,
                question=previous_chunk.question,
                original_text=previous_chunk.original_text,
                embedding_text=previous_chunk.embedding_text,
                metadata=previous_chunk.metadata,
            )
        ]

    @staticmethod
    def _join_piece_texts(pieces: list[_ChunkPiece]) -> str:
        return "\n\n".join(piece.text.strip() for piece in pieces if piece.text.strip()).strip()

    @staticmethod
    def _unique(values) -> list:
        result = []
        for value in values:
            if value not in result:
                result.append(value)
        return result

    @staticmethod
    def _unit_section_path(unit: ExtractedTextUnit) -> list[str]:
        raw_path = unit.source_location.get("section_path")
        if isinstance(raw_path, list):
            return [str(item) for item in raw_path if str(item).strip()]
        if unit.section_title:
            return [unit.section_title]
        return []

    @staticmethod
    def _longest_section_path(pieces: list[_ChunkPiece]) -> list[str]:
        paths = [piece.section_path for piece in pieces if piece.section_path]
        if not paths:
            return []
        return max(paths, key=len)

    @staticmethod
    def _chunk_unit_type(pieces: list[_ChunkPiece]) -> str:
        types = [piece.unit_type for piece in pieces]
        if "faq" in types:
            return "faq"
        if all(unit_type in {"table_row", "table_cell", "table_parent"} for unit_type in types):
            return "table"
        return "chunk"

    @staticmethod
    def _chunk_document_category(pieces: list[_ChunkPiece]) -> str:
        for piece in pieces:
            if piece.document_category != "general":
                return piece.document_category
        return "general"

    @staticmethod
    def _chunk_metadata(pieces: list[_ChunkPiece]) -> dict:
        metadata: dict = {}
        pages = [piece.page_number for piece in pieces if piece.page_number is not None]
        if pages:
            metadata["page_start"] = min(pages)
            metadata["page_end"] = max(pages)
        metadata["contains_ocr"] = any(piece.unit_type == "image_ocr" for piece in pieces)
        for piece in pieces:
            if piece.metadata:
                metadata.update({
                    key: value
                    for key, value in piece.metadata.items()
                    if key not in {"page_start", "page_end", "contains_ocr"}
                })
        return metadata


class StructureAwareTokenChunker(TokenChunker):
    grouped_unit_types = {"paragraph", "list_item", "table_row", "table_cell", "code", "image_ocr"}

    def chunk(self, extraction: ExtractionResult) -> list[TextChunk]:
        document_category = self.detect_document_category(extraction)
        if document_category == "faq":
            return self._faq_chunks(extraction)
        if document_category == "table":
            return self._table_chunks(extraction)
        pieces = self._structure_pieces(extraction)
        if not pieces:
            return []
        return self._pack_pieces(pieces)

    def detect_document_category(self, extraction: ExtractionResult) -> str:
        if self._looks_like_faq(extraction):
            return "faq"
        if extraction.units and all(unit.unit_type in {"table_row", "table_cell"} for unit in extraction.units):
            return "table"
        if extraction.document_type == "pdf":
            joined = extraction.text.casefold()
            if any(term in joined for term in ("balance sheet", "cash flow", "income statement", "annual report")):
                return "financial_report"
            if len([unit for unit in extraction.units if unit.unit_type == "heading"]) >= 3:
                return "report"
            return "pdf"
        return "general"

    def _pack_pieces(self, pieces: list[_ChunkPiece]) -> list[TextChunk]:
        chunks: list[TextChunk] = []
        current: list[_ChunkPiece] = []

        for piece in pieces:
            same_section = not current or current[-1].section_path == piece.section_path
            candidate_tokens = self.count_tokens(self._join_piece_texts([*current, piece]))
            should_flush = bool(current) and (
                not same_section
                or candidate_tokens > self.config.max_token_count
                or self.count_tokens(self._join_piece_texts(current)) >= self.config.target_token_count
            )
            if should_flush:
                chunks.append(self._build_chunk(current, len(chunks)))
                current = []
            current.append(piece)

        if current:
            chunks.append(self._build_chunk(current, len(chunks)))
        return chunks

    def _structure_pieces(self, extraction: ExtractionResult) -> list[_ChunkPiece]:
        pieces: list[_ChunkPiece] = []
        section_path: list[str] = []
        buffered_group: list[ExtractedTextUnit] = []
        buffered_type: str | None = None
        document_category = self.detect_document_category(extraction)
        extraction_units = self._without_repeated_pdf_margins(extraction.units) if extraction.document_type == "pdf" else extraction.units

        def flush_group() -> None:
            nonlocal buffered_group, buffered_type
            if not buffered_group:
                return
            text = "\n".join(unit.text for unit in buffered_group)
            pieces.extend(self._pieces_for_text(text, buffered_group, section_path, document_category))
            buffered_group = []
            buffered_type = None

        for unit in extraction_units:
            if unit.unit_type == "heading":
                flush_group()
                section_path = self._updated_section_path(section_path, unit)
                continue

            unit_path = self._inherited_section_path(unit, section_path)
            if unit_path != section_path:
                flush_group()
                section_path = unit_path

            if unit.unit_type in {"list_item", "table_row", "table_cell"}:
                if buffered_group and buffered_type != unit.unit_type:
                    flush_group()
                buffered_type = unit.unit_type
                buffered_group.append(unit)
                if self.count_tokens("\n".join(item.text for item in buffered_group)) > self.config.max_token_count:
                    last = buffered_group.pop()
                    flush_group()
                    buffered_type = unit.unit_type
                    buffered_group = [last]
                continue

            flush_group()
            pieces.extend(self._pieces_for_text(unit.text, [unit], section_path, document_category))

        flush_group()
        return pieces

    def _pieces_for_text(
        self,
        text: str,
        units: list[ExtractedTextUnit],
        section_path: list[str],
        document_category: str,
    ) -> list[_ChunkPiece]:
        source_unit_ids = [unit.unit_index for unit in units]
        page_number = next((unit.page_number for unit in units if unit.page_number), None)
        section_title = section_path[-1] if section_path else next(
            (unit.section_title for unit in units if unit.section_title),
            None,
        )
        source_location = self._merged_source_location(units, section_path)
        return [
            _ChunkPiece(
                text=segment,
                token_count=self.count_tokens(segment),
                source_unit_ids=source_unit_ids,
                page_number=page_number,
                section_title=section_title,
                section_path=section_path.copy(),
                source_location=source_location,
                unit_type=units[0].unit_type,
                document_category=document_category,
                metadata=self._unit_metadata(units),
            )
            for segment in self._split_text(text)
            if segment.strip()
        ]

    @staticmethod
    def _updated_section_path(
        current_path: list[str],
        heading: ExtractedTextUnit,
    ) -> list[str]:
        level = heading.source_location.get("level")
        if isinstance(level, int) and level > 0:
            return [*current_path[: level - 1], heading.text]
        return [heading.text]

    @staticmethod
    def _inherited_section_path(
        unit: ExtractedTextUnit,
        current_path: list[str],
    ) -> list[str]:
        raw_path = unit.source_location.get("section_path")
        if isinstance(raw_path, list):
            return [str(item) for item in raw_path if str(item).strip()]
        if unit.section_title and (not current_path or unit.section_title != current_path[-1]):
            return [unit.section_title]
        return current_path.copy()

    @staticmethod
    def _merged_source_location(
        units: list[ExtractedTextUnit],
        section_path: list[str],
    ) -> dict[str, SourceLocationValue]:
        location: dict[str, SourceLocationValue] = {}
        for unit in units:
            location.update(unit.source_location)
        return location

    def _faq_chunks(self, extraction: ExtractionResult) -> list[TextChunk]:
        chunks: list[TextChunk] = []
        for faq_index, (question, answer_units) in enumerate(self._faq_pairs(extraction), start=1):
            parent_id = f"faq-{faq_index}"
            answer_text = "\n\n".join(unit.text for unit in answer_units if unit.text.strip()).strip()
            if not answer_text:
                continue
            for child_text in self._split_answer_for_question(question, answer_text):
                text = f"Q: {question}\n\nA: {child_text}"
                piece = _ChunkPiece(
                    text=text,
                    token_count=self.count_tokens(text),
                    source_unit_ids=[unit.unit_index for unit in answer_units],
                    page_number=next((unit.page_number for unit in answer_units if unit.page_number), None),
                    section_title=next((unit.section_title for unit in answer_units if unit.section_title), None),
                    section_path=[],
                    source_location=self._merged_source_location(answer_units, []),
                    unit_type="faq",
                    document_category="faq",
                    parent_id=parent_id,
                    question=question,
                    original_text=child_text,
                    embedding_text=text,
                    metadata={"retrieval_representation": "question_plus_answer"},
                )
                chunks.append(self._build_chunk([piece], len(chunks)))
        return chunks

    def _split_answer_for_question(self, question: str, answer_text: str) -> list[str]:
        prefix = f"Q: {question}\n\nA: "
        available_tokens = self.config.max_token_count - self.count_tokens(prefix)
        if available_tokens < 1:
            available_tokens = 1
        token_ids = self.encoding.encode(answer_text)
        parts = [
            self.encoding.decode(token_ids[index:index + available_tokens]).strip()
            for index in range(0, len(token_ids), available_tokens)
        ]
        return [part for part in parts if part]

    def _table_chunks(self, extraction: ExtractionResult) -> list[TextChunk]:
        table_id = "table-1"
        headers = self._table_headers(extraction.units)
        title = extraction.title or next((unit.section_title for unit in extraction.units if unit.section_title), "Table")
        parent_text = f"{title}\nHeaders: {', '.join(headers)}" if headers else title
        parent_piece = _ChunkPiece(
            text=parent_text,
            token_count=self.count_tokens(parent_text),
            source_unit_ids=[unit.unit_index for unit in extraction.units],
            page_number=next((unit.page_number for unit in extraction.units if unit.page_number), None),
            section_title=title,
            section_path=[title] if title else [],
            source_location={},
            unit_type="table_parent",
            document_category="table",
            parent_id=table_id,
            original_text=parent_text,
            embedding_text=parent_text,
            metadata={"table_id": table_id, "headers": headers, "role": "parent"},
        )
        chunks = [self._build_chunk([parent_piece], 0)]
        row_group: list[ExtractedTextUnit] = []

        def flush_rows() -> None:
            nonlocal row_group
            if not row_group:
                return
            text = "\n".join(unit.text for unit in row_group)
            row_ids = [unit.source_location.get("row", unit.unit_index) for unit in row_group]
            piece = _ChunkPiece(
                text=text,
                token_count=self.count_tokens(text),
                source_unit_ids=[unit.unit_index for unit in row_group],
                page_number=next((unit.page_number for unit in row_group if unit.page_number), None),
                section_title=title,
                section_path=[title] if title else [],
                source_location=self._merged_source_location(row_group, []),
                unit_type="table_row",
                document_category="table",
                parent_id=table_id,
                original_text=text,
                embedding_text=f"{title}\nHeaders: {', '.join(headers)}\n{text}",
                metadata={
                    "table_id": table_id,
                    "row_ids": row_ids,
                    "headers": headers,
                    "role": "rows",
                    "structured_rows": [unit.text for unit in row_group],
                },
            )
            chunks.append(self._build_chunk([piece], len(chunks)))
            row_group = []

        for unit in extraction.units:
            candidate = "\n".join([*(item.text for item in row_group), unit.text])
            if row_group and self.count_tokens(candidate) > self.config.max_token_count:
                flush_rows()
            row_group.append(unit)
        flush_rows()
        return chunks

    def _without_repeated_pdf_margins(
        self,
        units: list[ExtractedTextUnit],
    ) -> list[ExtractedTextUnit]:
        page_count = len({unit.page_number for unit in units if unit.page_number})
        if page_count < 2:
            return units
        by_text: dict[str, set[int]] = {}
        for unit in units:
            normalized = " ".join(unit.text.split()).casefold()
            if unit.page_number and len(normalized) <= 80:
                by_text.setdefault(normalized, set()).add(unit.page_number)
        repeated = {
            text
            for text, pages in by_text.items()
            if len(pages) >= max(2, int(page_count * 0.5))
        }
        return [
            unit
            for unit in units
            if " ".join(unit.text.split()).casefold() not in repeated
        ]

    @staticmethod
    def _unit_metadata(units: list[ExtractedTextUnit]) -> dict:
        pages = [unit.page_number for unit in units if unit.page_number is not None]
        metadata = {
            "contains_ocr": any(unit.unit_type == "image_ocr" for unit in units),
        }
        if pages:
            metadata["page_start"] = min(pages)
            metadata["page_end"] = max(pages)
        if any(unit.unit_type in {"table_row", "table_cell"} for unit in units):
            metadata["headers"] = StructureAwareTokenChunker._table_headers(units)
        return metadata

    @staticmethod
    def _table_headers(units: list[ExtractedTextUnit]) -> list[str]:
        headers: list[str] = []
        for unit in units:
            for line in unit.text.splitlines():
                if ":" in line:
                    header = line.split(":", 1)[0].strip()
                    if header and header not in headers:
                        headers.append(header)
        return headers

    @staticmethod
    def _looks_like_faq(extraction: ExtractionResult) -> bool:
        if any(unit.unit_type in {"faq", "faq_question"} for unit in extraction.units):
            return True
        question_like = sum(
            1
            for unit in extraction.units
            if unit.text.strip().endswith("?") or unit.text.strip().casefold().startswith(("q:", "question:"))
        )
        return question_like >= 1 and len(extraction.units) >= 2

    @staticmethod
    def _faq_pairs(
        extraction: ExtractionResult,
    ) -> list[tuple[str, list[ExtractedTextUnit]]]:
        pairs: list[tuple[str, list[ExtractedTextUnit]]] = []
        current_question: str | None = None
        current_answer: list[ExtractedTextUnit] = []
        for unit in extraction.units:
            text = unit.text.strip()
            is_question = unit.unit_type == "faq_question" or text.endswith("?") or text.casefold().startswith(("q:", "question:"))
            if is_question:
                if current_question and current_answer:
                    pairs.append((current_question, current_answer))
                current_question = re.sub(r"^(q:|question:)\s*", "", text, flags=re.IGNORECASE).strip()
                current_answer = []
            elif current_question:
                answer_text = re.sub(r"^(a:|answer:)\s*", "", text, flags=re.IGNORECASE).strip()
                current_answer.append(unit.model_copy(update={"text": answer_text}))
        if current_question and current_answer:
            pairs.append((current_question, current_answer))
        return pairs


class EmbeddingProvider(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        ...


class HashingEmbeddingProvider:
    def __init__(self, dimensions: int = 64):
        self.dimensions = dimensions

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for token in re.findall(r"\w+", text.casefold(), flags=re.UNICODE):
            vector[hash(token) % self.dimensions] += 1.0
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]


class CachedEmbeddingProvider:
    def __init__(self, provider: EmbeddingProvider):
        self.provider = provider
        self.cache: dict[str, list[float]] = {}

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        missing = [text for text in texts if text not in self.cache]
        if missing:
            embeddings = self.provider.embed_texts(missing)
            for text, embedding in zip(missing, embeddings, strict=True):
                self.cache[text] = embedding
        return [self.cache[text] for text in texts]


class SemanticChunker(TokenChunker):
    def __init__(
        self,
        config: ChunkingConfig | None = None,
        embedding_provider: EmbeddingProvider | None = None,
    ):
        super().__init__(config)
        self.embedding_provider = CachedEmbeddingProvider(
            embedding_provider or HashingEmbeddingProvider()
        )

    def chunk(self, extraction: ExtractionResult) -> list[TextChunk]:
        pieces = [
            piece
            for unit in extraction.units
            for piece in self._semantic_pieces(unit)
        ]
        if not pieces:
            return []

        embeddings = self.embedding_provider.embed_texts([piece.text for piece in pieces])
        chunks: list[TextChunk] = []
        current: list[_ChunkPiece] = []
        previous_similarity: float | None = None

        for index, piece in enumerate(pieces):
            boundary = False
            if current and index > 0:
                similarity = self._cosine(embeddings[index - 1], embeddings[index])
                current_tokens = self.count_tokens(self._join_piece_texts(current))
                candidate_tokens = self.count_tokens(self._join_piece_texts([*current, piece]))
                similarity_drop = (
                    previous_similarity is not None
                    and previous_similarity - similarity >= self.config.semantic_similarity_drop_threshold
                )
                low_similarity = similarity <= 1 - self.config.semantic_similarity_drop_threshold
                boundary = (
                    candidate_tokens > self.config.max_token_count
                    or (
                        current_tokens >= self.config.semantic_min_token_count
                        and (similarity_drop or low_similarity)
                    )
                )
                previous_similarity = similarity

            if boundary:
                chunks.append(self._build_chunk(current, len(chunks)))
                current = []
            current.append(piece)

        if current:
            chunks.append(self._build_chunk(current, len(chunks)))
        return chunks

    def _semantic_pieces(self, unit: ExtractedTextUnit) -> list[_ChunkPiece]:
        parts = [
            part
            for paragraph in PARAGRAPH_SPLIT.split(unit.text)
            for part in SENTENCE_SPLIT.split(paragraph)
            if part.strip()
        ]
        return [
            _ChunkPiece(
                text=segment,
                token_count=self.count_tokens(segment),
                source_unit_ids=[unit.unit_index],
                page_number=unit.page_number,
                section_title=unit.section_title,
                section_path=self._unit_section_path(unit),
                source_location=unit.source_location,
                unit_type=unit.unit_type,
                document_category="semantic",
            )
            for part in parts
            for segment in self._split_text(part)
        ]

    @staticmethod
    def _cosine(left: list[float], right: list[float]) -> float:
        left_norm = math.sqrt(sum(value * value for value in left))
        right_norm = math.sqrt(sum(value * value for value in right))
        if not left_norm or not right_norm:
            return 0.0
        return sum(a * b for a, b in zip(left, right, strict=True)) / (left_norm * right_norm)


def chunk_extraction(
    extraction: ExtractionResult,
    config: ChunkingConfig | None = None,
) -> list[TextChunk]:
    return StructureAwareTokenChunker(config).chunk(extraction)
