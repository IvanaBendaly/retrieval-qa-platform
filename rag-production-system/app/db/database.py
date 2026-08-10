import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from app.core.file_utils import ensure_directory_exists

DATABASE_PATH = Path("data/rag.db")


def connect(database_path: Path | None = None) -> sqlite3.Connection:
    path = database_path or DATABASE_PATH
    ensure_directory_exists(path.parent)
    connection = sqlite3.connect(path)
    # ENABLES the ability to call a row by its name for iexample row["original_name"]
    connection.row_factory = sqlite3.Row
    # enables the ability of foreign keys
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def database_session(
    database_path: Path | None = None,
) -> Generator[sqlite3.Connection, None, None]:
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
                    status IN ('uploaded', 'processing', 'extracted', 'extraction_failed')
                ),
                version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
                title TEXT,
                author TEXT,
                extraction_metadata TEXT,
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
                unit_type TEXT NOT NULL DEFAULT 'paragraph',
                source_location TEXT,
                FOREIGN KEY (document_id) REFERENCES documents(id)
                    ON DELETE CASCADE,
                UNIQUE (document_id, unit_index)
            );

            CREATE INDEX IF NOT EXISTS ix_extracted_units_document_id
                ON extracted_units(document_id);

            CREATE TABLE IF NOT EXISTS text_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
                text TEXT NOT NULL CHECK (length(text) > 0),
                token_count INTEGER NOT NULL CHECK (token_count > 0),
                source_unit_ids TEXT NOT NULL,
                page_numbers TEXT NOT NULL,
                section_titles TEXT NOT NULL,
                section_path TEXT NOT NULL,
                source_locations TEXT NOT NULL,
                unit_type TEXT NOT NULL DEFAULT 'chunk',
                document_category TEXT NOT NULL DEFAULT 'general',
                parent_id TEXT,
                question TEXT,
                original_text TEXT,
                embedding_text TEXT,
                metadata TEXT NOT NULL DEFAULT '{}',
                chunking_strategy TEXT NOT NULL,
                chunking_strategy_version TEXT NOT NULL,
                tokenizer_model_name TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id)
                    ON DELETE CASCADE,
                UNIQUE (document_id, chunk_index)
            );

            CREATE INDEX IF NOT EXISTS ix_text_chunks_document_id
                ON text_chunks(document_id);
            """
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(extracted_units)")}
        if "unit_type" not in columns:
            connection.execute("ALTER TABLE extracted_units ADD COLUMN unit_type TEXT NOT NULL DEFAULT 'paragraph'")
        if "source_location" not in columns:
            connection.execute("ALTER TABLE extracted_units ADD COLUMN source_location TEXT")
        document_columns = {row[1] for row in connection.execute("PRAGMA table_info(documents)")}
        if "version" not in document_columns:
            connection.execute("ALTER TABLE documents ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        if "extraction_metadata" not in document_columns:
            connection.execute("ALTER TABLE documents ADD COLUMN extraction_metadata TEXT")
        chunk_columns = {row[1] for row in connection.execute("PRAGMA table_info(text_chunks)")}
        if chunk_columns and "section_path" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN section_path TEXT NOT NULL DEFAULT '[]'")
        if chunk_columns and "unit_type" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN unit_type TEXT NOT NULL DEFAULT 'chunk'")
        if chunk_columns and "document_category" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN document_category TEXT NOT NULL DEFAULT 'general'")
        if chunk_columns and "parent_id" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN parent_id TEXT")
        if chunk_columns and "question" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN question TEXT")
        if chunk_columns and "original_text" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN original_text TEXT")
        if chunk_columns and "embedding_text" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN embedding_text TEXT")
        if chunk_columns and "metadata" not in chunk_columns:
            connection.execute("ALTER TABLE text_chunks ADD COLUMN metadata TEXT NOT NULL DEFAULT '{}'")
