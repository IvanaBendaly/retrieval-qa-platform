import sqlite3
from datetime import datetime, timezone
from uuid import UUID

from app.db.database import database_session, initialize_database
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
                document_type, size_bytes, content_hash, storage_path, status, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'uploaded', ?)""",
                (str(stored.document_id), stored.original_filename, stored.stored_filename,
                 stored.final_path.suffix.lower().lstrip("."), stored.size_bytes,
                 stored.content_hash, str(stored.final_path), datetime.now(timezone.utc).isoformat()),
            )
    except sqlite3.IntegrityError as error:
        raise DuplicateDocumentError("This exact document has already been uploaded.") from error


def save_extraction(document_id: UUID | str, extraction: ExtractionResult) -> None:
    with database_session() as connection:
        connection.execute("DELETE FROM extracted_units WHERE document_id = ?", (str(document_id),))
        connection.executemany(
            """INSERT INTO extracted_units
            (document_id, unit_index, text, page_number, section_title, unit_type)
            VALUES (?, ?, ?, ?, ?, ?)""",
            [(str(document_id), u.unit_index, u.text, u.page_number, u.section_title, u.unit_type)
             for u in extraction.units],
        )
        connection.execute(
            """UPDATE documents SET status='extracted', title=?, author=?, extraction_error=NULL
            WHERE id=?""", (extraction.title, extraction.author, str(document_id)),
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
        title=row["title"], error=row["extraction_error"], uploaded_at=row["uploaded_at"])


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
    extraction = None
    if units:
        extraction = ExtractionResult(document_type=row["document_type"], title=row["title"], author=row["author"],
            units=[ExtractedTextUnit(text=u["text"], unit_index=u["unit_index"], page_number=u["page_number"],
                    section_title=u["section_title"], unit_type=u["unit_type"]) for u in units])
    return DocumentDetail(**_summary(row).model_dump(), content_hash=row["content_hash"], extraction=extraction)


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
