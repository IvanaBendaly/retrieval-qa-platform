# RAG Knowledge Assistant

A FastAPI document ingestion service for building a local knowledge base. It accepts common document formats, extracts structured text units, stores the source file and extraction result, and exposes a small web UI plus REST endpoints for upload, listing, reprocessing, and deletion.

## Ingestion Features

- Upload documents through the REST API or the built-in web UI.
- Batch ingest multiple documents with per-file success/failure results.
- Validate supported file types and reject missing, empty, oversized, duplicate, or unreadable files.
- Preserve document metadata including original file name, document type, upload date, author, version, parser metadata, page number, section title, and source location.
- Store extraction failures on the document record so failed uploads can be inspected and retried.
- Generate and persist token-limited text chunks for downstream embedding.
- Current supported sources are local document uploads; web-page ingestion can be added later as another parser/source adapter.

## Supported Formats

- PDF: PyMuPDF native text/layout extraction, embedded image OCR, full-page OCR fallback for scanned pages
- DOCX: paragraphs, headings, tables, headers, footers, footnotes, text boxes, image OCR, title and author metadata
- TXT: UTF-8 BOM and Windows-1252 fallback detection, with extracted-character limiting
- Markdown: ATX headings, paragraph blocks, list items, fenced code blocks, and optional YAML front matter
- HTML: headings, paragraphs, nested list items, table cells, entity decoding, section titles, and boilerplate exclusion
- CSV: dialect sniffing, conservative header detection, duplicate/empty column handling, ragged rows, and row provenance
- JSON

## Requirements

- Python 3.11+
- Tesseract OCR installed and available on `PATH`
- Python packages from `requirements.txt`

PDF extraction intentionally uses:

- `PyMuPDF` for PDF text blocks, image blocks, metadata, and page rendering
- `pytesseract` for OCR
- `Pillow` for image decoding

The older `pypdf` and `pypdfium2` dependencies are no longer needed.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If Tesseract is installed outside `PATH`, configure it before running the app according to your local Tesseract installation.

## Run

```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

Open:

- Web UI: `http://127.0.0.1:8000/`
- API docs: `http://127.0.0.1:8000/docs`

## API

- `POST /documents/upload`: upload one document
- `POST /documents/batch`: upload multiple documents
- `GET /documents`: list uploaded documents
- `GET /documents/{document_id}`: retrieve document status and extraction result
- `POST /documents/{document_id}/reprocess`: rerun extraction for a stored source file
- `DELETE /documents/{document_id}`: delete a document and its stored file
- `GET /health`: health check

## Extraction Output

Each parser returns an `ExtractionResult` with:

- `document_type`
- `units`: consecutively indexed text units
- optional `title` and `author`
- parser metadata such as page counts, OCR counts, row counts, or root type

Each extracted unit includes:

- `text`
- `unit_index`
- optional `page_number`
- optional `section_title`
- optional `source_location`
- `unit_type`

All parsers share the same final contract: the source file must exist, empty units are removed, text is conservatively normalized, units are renumbered consecutively, unexpected parser failures are wrapped as `ParserError`, and successful results contain at least one readable unit.

## Chunking

Successful extractions are chunked with the tokenizer associated with the configured embedding model. The default configuration uses `text-embedding-3-small`, a target size of 700 tokens, a hard maximum of 8191 tokens, and 100 tokens of overlap.

The default strategy is structure-aware chunking. It consumes typed extraction units, treats headings as context, combines consecutive paragraphs within the same section, keeps lists and tables together when they fit, avoids combining unrelated sections, and attaches inherited section hierarchy as `section_path`, such as `["Installation", "Windows"]`.

The chunking engine also recognizes document categories and applies policy-specific behavior without creating separate chunkers for every case:

- PDFs preserve page numbers, page spans, section headings, OCR provenance, and source unit IDs. Repeated short text across pages is treated as likely header/footer content and removed from chunks. Chunks can cross page boundaries when section context and token budget allow it, and record `page_start`, `page_end`, and `contains_ocr`.
- FAQs keep each question with its answer. If an answer must be split, the question is repeated in each child chunk. Chunks store `question`, `parent_id`, `original_text`, and a retrieval-oriented `embedding_text` containing question plus answer.
- Tables produce a parent table chunk with title/header context plus searchable row-child chunks. Row chunks retain row IDs, headers, structured row text, normalized embedding text, and parent table ID.
- Reports and financial reports are detected from PDF structure/content. They preserve heading hierarchy, section paths, report title context, and avoid mixing unrelated sections.
- Code-specific chunking is future work because code files are not currently supported upload types. When code ingestion is added, it should use language parsers such as Python `ast` or Tree-sitter rather than regex.

Chunking prefers natural boundaries in this order:

- paragraphs
- sentences
- punctuation
- token boundary fallback

Each persisted chunk includes `token_count`, `chunk_index`, source unit IDs, page numbers, section titles, source locations, tokenizer/model name, strategy name, and strategy version. Empty chunks are never emitted, and chunks are validated against the configured maximum token count.

A simple semantic chunker is also available for later retrieval experiments. It splits text into sentence or paragraph-sized groups, batches and caches embeddings, compares adjacent groups with cosine similarity, creates boundaries when similarity drops, and still enforces minimum and maximum token budgets. The built-in hashing embedding provider keeps this path usable offline; a production embedding provider can be injected behind the same interface.

## Testing

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s app\tests
```
