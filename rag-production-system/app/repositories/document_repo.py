import json
import sqlite3
from uuid import UUID

from app.db.database import database_session, initialize_database
from app.schemas.chunking import TextChunk
from app.schemas.documents import DocumentDetail, DocumentSummary, StoredDocument
from app.schemas.extraction import ExtractedTextUnit, ExtractionResult


class DuplicateDocumentError(Exception):
    pass


class DocumentNotFoundError(Exception):
    pass


def create_document(stored: StoredDocument) -> None:
    initialize_database()
    try:
        with database_session() as connection:
            connection.execute(
                """INSERT INTO documents (id, original_filename, stored_filename,
                document_type, size_bytes, content_hash, storage_path, status, version, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'uploaded', ?, ?)""",
                (str(stored.document_id), stored.original_filename, stored.stored_filename,
                 stored.document_type, stored.size_bytes,
                 stored.content_hash, str(stored.final_path), stored.version,
                 stored.uploaded_at.isoformat()),
            )
    except sqlite3.IntegrityError as error:
        raise DuplicateDocumentError("This exact document has already been uploaded.") from error


def save_extraction(document_id: UUID | str, extraction: ExtractionResult) -> None:
    with database_session() as connection:
        connection.execute("DELETE FROM extracted_units WHERE document_id = ?", (str(document_id),))
        connection.execute("DELETE FROM text_chunks WHERE document_id = ?", (str(document_id),))
        connection.executemany(
            """INSERT INTO extracted_units
            (document_id, unit_index, text, page_number, section_title, unit_type, source_location)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [(str(document_id), u.unit_index, u.text, u.page_number, u.section_title, u.unit_type,
              json.dumps(u.source_location))
             for u in extraction.units],
        )
        connection.execute(
            """UPDATE documents SET status='extracted', title=?, author=?,
            extraction_metadata=?, extraction_error=NULL
            WHERE id=?""",
            (
                extraction.title,
                extraction.author,
                json.dumps(extraction.metadata),
                str(document_id),
            ),
        )


def save_chunks(document_id: UUID | str, chunks: list[TextChunk]) -> None:
    with database_session() as connection:
        connection.execute("DELETE FROM text_chunks WHERE document_id = ?", (str(document_id),))
        connection.executemany(
            """INSERT INTO text_chunks
            (document_id, chunk_index, text, token_count, source_unit_ids,
            page_numbers, section_titles, section_path, source_locations,
            unit_type, document_category, parent_id, question, original_text,
            embedding_text, metadata, chunking_strategy,
            chunking_strategy_version, tokenizer_model_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    str(document_id),
                    chunk.chunk_index,
                    chunk.text,
                    chunk.token_count,
                    json.dumps(chunk.source_unit_ids),
                    json.dumps(chunk.page_numbers),
                    json.dumps(chunk.section_titles),
                    json.dumps(chunk.section_path),
                    json.dumps(chunk.source_locations),
                    chunk.unit_type,
                    chunk.document_category,
                    chunk.parent_id,
                    chunk.question,
                    chunk.original_text,
                    chunk.embedding_text,
                    json.dumps(chunk.metadata),
                    chunk.chunking_strategy,
                    chunk.chunking_strategy_version,
                    chunk.tokenizer_model_name,
                )
                for chunk in chunks
            ],
        )


def mark_processing(document_id: UUID | str) -> None:
    with database_session() as connection:
        connection.execute("UPDATE documents SET status='processing', extraction_error=NULL WHERE id=?", (str(document_id),))


def mark_extraction_failed(document_id: UUID | str, message: str) -> None:
    with database_session() as connection:
        connection.execute("UPDATE documents SET status='extraction_failed', extraction_error=? WHERE id=?", (message, str(document_id)))


def _summary(row) -> DocumentSummary:
    return DocumentSummary(document_id=row["id"], original_filename=row["original_filename"],
        document_type=row["document_type"], size_bytes=row["size_bytes"], status=row["status"],
        title=row["title"], author=row["author"], version=row["version"],
        error=row["extraction_error"], uploaded_at=row["uploaded_at"])


def list_documents() -> list[DocumentSummary]:
    initialize_database()
    with database_session() as connection:
        rows = connection.execute("SELECT * FROM documents ORDER BY uploaded_at DESC").fetchall()
    return [_summary(row) for row in rows]


def get_document(document_id: UUID | str) -> DocumentDetail:
    initialize_database()
    with database_session() as connection:
        row = connection.execute("SELECT * FROM documents WHERE id=?", (str(document_id),)).fetchone()
        if row is None: raise DocumentNotFoundError("Document not found.")
        units = connection.execute("SELECT * FROM extracted_units WHERE document_id=? ORDER BY unit_index", (str(document_id),)).fetchall()
        chunks = connection.execute("SELECT * FROM text_chunks WHERE document_id=? ORDER BY chunk_index", (str(document_id),)).fetchall()
    extraction = None
    if units:
        extraction = ExtractionResult(document_type=row["document_type"], title=row["title"], author=row["author"],
            metadata=json.loads(row["extraction_metadata"] or "{}"),
            units=[ExtractedTextUnit(text=u["text"], unit_index=u["unit_index"], page_number=u["page_number"],
                    section_title=u["section_title"], unit_type=u["unit_type"],
                    source_location=json.loads(u["source_location"] or "{}")) for u in units])
    text_chunks = [
        TextChunk(
            text=chunk["text"],
            chunk_index=chunk["chunk_index"],
            token_count=chunk["token_count"],
            source_unit_ids=json.loads(chunk["source_unit_ids"]),
            page_numbers=json.loads(chunk["page_numbers"]),
            section_titles=json.loads(chunk["section_titles"]),
            section_path=json.loads(chunk["section_path"] or "[]"),
            source_locations=json.loads(chunk["source_locations"]),
            unit_type=chunk["unit_type"],
            document_category=chunk["document_category"],
            parent_id=chunk["parent_id"],
            question=chunk["question"],
            original_text=chunk["original_text"],
            embedding_text=chunk["embedding_text"],
            metadata=json.loads(chunk["metadata"] or "{}"),
            chunking_strategy=chunk["chunking_strategy"],
            chunking_strategy_version=chunk["chunking_strategy_version"],
            tokenizer_model_name=chunk["tokenizer_model_name"],
        )
        for chunk in chunks
    ]
    return DocumentDetail(**_summary(row).model_dump(), content_hash=row["content_hash"], extraction=extraction, chunks=text_chunks)


def get_storage_path(document_id: UUID | str) -> str:
    with database_session() as connection:
        row = connection.execute("SELECT storage_path FROM documents WHERE id=?", (str(document_id),)).fetchone()
    if row is None: raise DocumentNotFoundError("Document not found.")
    return row["storage_path"]


def delete_document_record(document_id: UUID | str) -> str:
    path = get_storage_path(document_id)
    with database_session() as connection:
        connection.execute("DELETE FROM documents WHERE id=?", (str(document_id),))
    return path
