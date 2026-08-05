import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from app.core.file_utils import ensure_directory_exists

DATABASE_PATH = Path("data/rag.db")


def connect(database_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign-key enforcement enabled."""
    ensure_directory_exists(DATABASE_PATH)
    path = database_path or DATABASE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    # ENABLES the ability to call a row by its name for iexample row["original_name"]
    connection.row_factory = sqlite3.Row
    # enables the ability of foreign keys
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def database_session(
    database_path: Path | None = None,
) -> Iterator[sqlite3.Connection]:
    """Commit a unit of work, or roll it back when an operation fails."""
    connection = connect(database_path)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(database_path: Path | None = None) -> None:
    """Create the minimal ingestion tables when they do not yet exist."""
    with database_session(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL UNIQUE,
                document_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
                content_hash TEXT NOT NULL UNIQUE,
                storage_path TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('uploaded', 'extracted', 'extraction_failed')
                ),
                title TEXT,
                author TEXT,
                extraction_error TEXT,
                uploaded_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS extracted_units (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                unit_index INTEGER NOT NULL CHECK (unit_index >= 0),
                text TEXT NOT NULL CHECK (length(text) > 0),
                page_number INTEGER CHECK (page_number >= 1),
                section_title TEXT,
                FOREIGN KEY (document_id) REFERENCES documents(id)
                    ON DELETE CASCADE,
                UNIQUE (document_id, unit_index)
            );

            CREATE INDEX IF NOT EXISTS ix_extracted_units_document_id
                ON extracted_units(document_id);
            """
        )