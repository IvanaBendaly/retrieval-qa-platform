import sqlite3
from datetime import datetime, timezone

from app.db.database import database_session, initialize_database
from app.schemas.documents import StoredDocument
from app.schemas.extraction import ExtractionResult



class DuplicateDocumentError(Exception):
    """Raised when the exact uploaded bytes already exist."""


def create_document(stored: StoredDocument) -> None:
    """Persist metadata for a newly stored raw document."""
    initialize_database()
    try:
        with database_session() as connection:
            connection.execute(
                """
                INSERT INTO documents (
                    id, original_filename, stored_filename, document_type,
                    size_bytes, content_hash, storage_path, status, uploaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'uploaded', ?)
                """,
                (
                    str(stored.document_id),
                    stored.original_filename,
                    stored.stored_filename,
                    stored.final_path.suffix.lower().lstrip("."),
                    stored.size_bytes,
                    stored.content_hash,
                    str(stored.final_path),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    except sqlite3.IntegrityError as error:
        if "documents.content_hash" in str(error):
            raise DuplicateDocumentError(
                "This exact document has already been uploaded."
            ) from error
        raise


def save_extraction(document_id: str, extraction: ExtractionResult) -> None:
    """Persist extracted units and mark their document as extracted atomically."""
    with database_session() as connection:
        connection.executemany(
            """
            INSERT INTO extracted_units (
                document_id, unit_index, text, page_number, section_title
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    document_id,
                    unit.unit_index,
                    unit.text,
                    unit.page_number,
                    unit.section_title,
                )
                for unit in extraction.units
            ],
        )
        connection.execute(
            """
            UPDATE documents
            SET status = 'extracted', title = ?, author = ?, extraction_error = NULL
            WHERE id = ?
            """,
            (extraction.title, extraction.author, document_id),
        )


def mark_extraction_failed(document_id: str, message: str) -> None:
    with database_session() as connection:
        connection.execute(
            """
            UPDATE documents
            SET status = 'extraction_failed', extraction_error = ?
            WHERE id = ?
            """,
            (message, document_id),
        )