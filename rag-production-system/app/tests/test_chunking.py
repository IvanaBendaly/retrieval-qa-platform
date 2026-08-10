import unittest

from app.schemas.chunking import ChunkingConfig
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult
from app.services.chunking_service import (
    CachedEmbeddingProvider,
    SemanticChunker,
    StructureAwareTokenChunker,
    TokenChunker,
    chunk_extraction,
)


class ChunkingTests(unittest.TestCase):
    def make_chunker(self, max_tokens=5, target_tokens=5, overlap=0):
        return TokenChunker(ChunkingConfig(
            target_token_count=target_tokens,
            max_token_count=max_tokens,
            overlap_token_count=overlap,
        ))

    def text_with_tokens(self, chunker: TokenChunker, token_count: int) -> str:
        token_ids = chunker.encoding.encode(" ".join(["hello"] * 200))
        text = chunker.encoding.decode(token_ids[:token_count])
        self.assertEqual(chunker.count_tokens(text), token_count)
        return text

    def extraction(self, text: str) -> ExtractionResult:
        return ExtractionResult(
            document_type="txt",
            units=[
                ExtractedTextUnit(
                    text=text,
                    unit_index=0,
                    page_number=2,
                    section_title="Intro",
                    source_location={"row": 7},
                )
            ],
        )

    def test_exactly_maximum_tokens_produces_one_chunk(self):
        chunker = self.make_chunker(max_tokens=5)
        chunks = chunker.chunk(self.extraction(self.text_with_tokens(chunker, 5)))

        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].token_count, 5)
        self.assertEqual(chunks[0].chunk_index, 0)

    def test_one_token_over_maximum_splits(self):
        chunker = self.make_chunker(max_tokens=5)
        chunks = chunker.chunk(self.extraction(self.text_with_tokens(chunker, 6)))

        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(0 < chunk.token_count <= 5 for chunk in chunks))

    def test_one_huge_paragraph_falls_back_to_token_boundary(self):
        chunker = self.make_chunker(max_tokens=8)
        text = "supercalifragilisticexpialidocious" * 20

        chunks = chunker.chunk(self.extraction(text))

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(chunk.token_count <= 8 for chunk in chunks))
        self.assertTrue(all(chunk.text for chunk in chunks))

    def test_unicode_and_multilingual_text_is_token_limited(self):
        chunker = self.make_chunker(max_tokens=10)
        text = "Hello مرحبا 你好. Another sentence with café and résumé."

        chunks = chunker.chunk(self.extraction(text))

        self.assertTrue(chunks)
        self.assertTrue(all(chunk.token_count <= 10 for chunk in chunks))
        self.assertIn("مرحبا", " ".join(chunk.text for chunk in chunks))

    def test_whitespace_only_content_produces_no_chunks(self):
        chunks = chunk_extraction(self.extraction("   \n\t  "))

        self.assertEqual(chunks, [])

    def test_chunk_metadata_is_preserved(self):
        chunker = self.make_chunker(max_tokens=20)
        chunks = chunker.chunk(self.extraction("Metadata rich text."))

        chunk = chunks[0]
        self.assertEqual(chunk.source_unit_ids, [0])
        self.assertEqual(chunk.page_numbers, [2])
        self.assertEqual(chunk.section_titles, ["Intro"])
        self.assertEqual(chunk.source_locations, [{"row": 7}])
        self.assertEqual(chunk.chunking_strategy, "structure_aware_token")
        self.assertEqual(chunk.chunking_strategy_version, "1.0")
        self.assertEqual(chunk.tokenizer_model_name, "text-embedding-3-small")

    def test_overlap_is_configurable_and_respects_maximum(self):
        chunker = self.make_chunker(max_tokens=8, target_tokens=5, overlap=2)
        text = "First sentence. Second sentence. Third sentence. Fourth sentence."

        chunks = chunker.chunk(self.extraction(text))

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(chunk.token_count <= 8 for chunk in chunks))


class StructureAwareChunkingTests(unittest.TestCase):
    def make_chunker(self, max_tokens=80, target_tokens=60):
        return StructureAwareTokenChunker(ChunkingConfig(
            target_token_count=target_tokens,
            max_token_count=max_tokens,
            overlap_token_count=0,
        ))

    def test_headings_are_context_and_paragraphs_combine_within_section(self):
        extraction = ExtractionResult(
            document_type="markdown",
            units=[
                ExtractedTextUnit(text="Installation", unit_index=0, unit_type="heading", source_location={"level": 1}),
                ExtractedTextUnit(text="Windows", unit_index=1, unit_type="heading", source_location={"level": 2}),
                ExtractedTextUnit(text="Download the installer.", unit_index=2, unit_type="paragraph", section_title="Windows"),
                ExtractedTextUnit(text="Run setup.", unit_index=3, unit_type="paragraph", section_title="Windows"),
                ExtractedTextUnit(text="Linux", unit_index=4, unit_type="heading", source_location={"level": 2}),
                ExtractedTextUnit(text="Use the package manager.", unit_index=5, unit_type="paragraph", section_title="Linux"),
            ],
        )

        chunks = self.make_chunker().chunk(extraction)

        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].section_path, ["Installation", "Windows"])
        self.assertEqual(chunks[0].source_unit_ids, [2, 3])
        self.assertIn("Download the installer.\n\nRun setup.", chunks[0].text)
        self.assertEqual(chunks[1].section_path, ["Installation", "Linux"])
        self.assertNotIn("Windows", chunks[1].section_path)

    def test_lists_are_kept_together_when_they_fit(self):
        extraction = ExtractionResult(
            document_type="markdown",
            units=[
                ExtractedTextUnit(text="Steps", unit_index=0, unit_type="heading", source_location={"level": 1}),
                ExtractedTextUnit(text="Install Python", unit_index=1, unit_type="list_item", section_title="Steps"),
                ExtractedTextUnit(text="Install dependencies", unit_index=2, unit_type="list_item", section_title="Steps"),
            ],
        )

        chunks = self.make_chunker().chunk(extraction)

        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, "Install Python\nInstall dependencies")
        self.assertEqual(chunks[0].source_unit_ids, [1, 2])
        self.assertEqual(chunks[0].section_path, ["Steps"])

    def test_structure_aware_default_is_used_by_chunk_extraction(self):
        extraction = ExtractionResult(
            document_type="markdown",
            units=[
                ExtractedTextUnit(text="A", unit_index=0, unit_type="heading", source_location={"level": 1}),
                ExtractedTextUnit(text="First section.", unit_index=1, section_title="A"),
                ExtractedTextUnit(text="B", unit_index=2, unit_type="heading", source_location={"level": 1}),
                ExtractedTextUnit(text="Second section.", unit_index=3, section_title="B"),
            ],
        )

        chunks = chunk_extraction(extraction)

        self.assertEqual([chunk.section_path for chunk in chunks], [["A"], ["B"]])


class _FakeEmbeddingProvider:
    def __init__(self):
        self.calls = 0

    def embed_texts(self, texts):
        self.calls += 1
        mapping = {
            "Cat purrs.": [1.0, 0.0],
            "Kitten naps.": [0.9, 0.1],
            "Quantum fields oscillate.": [0.0, 1.0],
        }
        return [mapping[text] for text in texts]


class SemanticChunkingTests(unittest.TestCase):
    def test_semantic_chunker_splits_on_similarity_drop(self):
        provider = _FakeEmbeddingProvider()
        chunker = SemanticChunker(
            ChunkingConfig(
                target_token_count=50,
                max_token_count=50,
                overlap_token_count=0,
                semantic_min_token_count=1,
                semantic_similarity_drop_threshold=0.2,
                strategy="semantic_similarity",
            ),
            embedding_provider=provider,
        )
        extraction = ExtractionResult(
            document_type="txt",
            units=[
                ExtractedTextUnit(
                    text="Cat purrs. Kitten naps. Quantum fields oscillate.",
                    unit_index=0,
                )
            ],
        )

        chunks = chunker.chunk(extraction)

        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].text, "Cat purrs.\n\nKitten naps.")
        self.assertEqual(chunks[1].text, "Quantum fields oscillate.")
        self.assertEqual(provider.calls, 1)

    def test_cached_embedding_provider_batches_and_reuses_embeddings(self):
        provider = _FakeEmbeddingProvider()
        cached = CachedEmbeddingProvider(provider)

        first = cached.embed_texts(["Cat purrs.", "Kitten naps."])
        second = cached.embed_texts(["Cat purrs.", "Kitten naps."])

        self.assertEqual(first, second)
        self.assertEqual(provider.calls, 1)


class PolicyAwareChunkingTests(unittest.TestCase):
    def chunker(self, max_tokens=80, target_tokens=60):
        return StructureAwareTokenChunker(ChunkingConfig(
            target_token_count=target_tokens,
            max_token_count=max_tokens,
            overlap_token_count=0,
        ))

    def test_pdf_policy_filters_repeated_headers_and_records_page_span(self):
        extraction = ExtractionResult(
            document_type="pdf",
            units=[
                ExtractedTextUnit(text="Company Confidential", unit_index=0, page_number=1),
                ExtractedTextUnit(text="Risk factors begin on this page.", unit_index=1, page_number=1, section_title="Risk Factors"),
                ExtractedTextUnit(text="Company Confidential", unit_index=2, page_number=2),
                ExtractedTextUnit(text="and continue without a section break.", unit_index=3, page_number=2, section_title="Risk Factors"),
                ExtractedTextUnit(text="OCR note", unit_index=4, page_number=2, unit_type="image_ocr", section_title="Risk Factors"),
            ],
        )

        chunks = self.chunker().chunk(extraction)

        self.assertEqual(len(chunks), 1)
        self.assertNotIn("Company Confidential", chunks[0].text)
        self.assertEqual(chunks[0].page_numbers, [1, 2])
        self.assertEqual(chunks[0].source_unit_ids, [1, 3, 4])
        self.assertEqual(chunks[0].metadata["page_start"], 1)
        self.assertEqual(chunks[0].metadata["page_end"], 2)
        self.assertTrue(chunks[0].metadata["contains_ocr"])
        self.assertEqual(chunks[0].document_category, "pdf")

    def test_financial_report_is_classified_from_content(self):
        extraction = ExtractionResult(
            document_type="pdf",
            units=[
                ExtractedTextUnit(text="Annual Report", unit_index=0, unit_type="heading", source_location={"level": 1}),
                ExtractedTextUnit(text="Balance Sheet", unit_index=1, section_title="Annual Report"),
                ExtractedTextUnit(text="Cash Flow", unit_index=2, section_title="Annual Report"),
            ],
        )

        chunks = self.chunker().chunk(extraction)

        self.assertEqual(chunks[0].document_category, "financial_report")
        self.assertEqual(chunks[0].section_path, ["Annual Report"])

    def test_faq_policy_keeps_question_with_answer_and_repeats_long_question(self):
        extraction = ExtractionResult(
            document_type="html",
            units=[
                ExtractedTextUnit(text="How do I reset my password?", unit_index=0, unit_type="heading"),
                ExtractedTextUnit(text="Use the reset link. Then check your email. Finally sign in again.", unit_index=1),
            ],
        )
        chunker = self.chunker(max_tokens=12, target_tokens=10)

        chunks = chunker.chunk(extraction)

        self.assertTrue(all(chunk.unit_type == "faq" for chunk in chunks))
        self.assertTrue(all(chunk.question == "How do I reset my password?" for chunk in chunks))
        self.assertTrue(all(chunk.text.startswith("Q: How do I reset my password?") for chunk in chunks))
        self.assertTrue(all(chunk.parent_id == "faq-1" for chunk in chunks))
        self.assertTrue(all(chunk.embedding_text.startswith("Q:") for chunk in chunks))
        self.assertTrue(all(chunk.original_text for chunk in chunks))

    def test_table_policy_creates_parent_and_searchable_row_children(self):
        extraction = ExtractionResult(
            document_type="csv",
            title="Applicants",
            units=[
                ExtractedTextUnit(text="Name: Ivana\nYear: 2026\nField: AI\nLocation: Lebanon", unit_index=0, unit_type="table_row", source_location={"row": 2}),
                ExtractedTextUnit(text="Name: Omar\nYear: 2025\nField: Data\nLocation: Jordan", unit_index=1, unit_type="table_row", source_location={"row": 3}),
            ],
        )

        chunks = self.chunker().chunk(extraction)

        self.assertEqual(chunks[0].unit_type, "table")
        self.assertEqual(chunks[0].metadata["role"], "parent")
        self.assertEqual(chunks[0].metadata["headers"], ["Name", "Year", "Field", "Location"])
        self.assertEqual(chunks[1].parent_id, "table-1")
        self.assertEqual(chunks[1].metadata["row_ids"], [2, 3])
        self.assertIn("Name: Ivana", chunks[1].text)
        self.assertIn("Headers: Name, Year, Field, Location", chunks[1].embedding_text)

    def test_code_documents_are_future_work_not_specialized_policy(self):
        extraction = ExtractionResult(
            document_type="markdown",
            units=[
                ExtractedTextUnit(text="def reprocess():\n    return True", unit_index=0, unit_type="code"),
            ],
        )

        chunks = self.chunker().chunk(extraction)

        self.assertEqual(chunks[0].unit_type, "chunk")
        self.assertEqual(chunks[0].document_category, "general")


if __name__ == "__main__":
    unittest.main()
