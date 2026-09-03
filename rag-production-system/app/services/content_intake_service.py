import hashlib
import codecs
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import ContentBlob, IngestionState, Source, SourceKind, SourceVersion
from app.storage.base import BlobStorage, StorageError


DEFAULT_MAX_SIZE_BYTES = 20 * 1024 * 1024
STREAM_CHUNK_SIZE = 1024 * 1024
CODE_EXTENSIONS = {
    ".c", ".cc", ".cpp", ".cs", ".go", ".h", ".html", ".java", ".js",
    ".jsx", ".py", ".rb", ".rs", ".sh", ".sql", ".ts", ".tsx",
}
KIND_EXTENSIONS = {
    SourceKind.CODE: CODE_EXTENSIONS,
    SourceKind.TEST: CODE_EXTENSIONS,
    SourceKind.DOCUMENTATION: {".md", ".markdown", ".txt"},
    SourceKind.LOG: {".json", ".log", ".txt"},
    SourceKind.STACK_TRACE: {".json", ".log", ".trace", ".txt"},
    SourceKind.INCIDENT: {".json", ".md", ".markdown", ".txt"},
    SourceKind.RUNBOOK: {".md", ".markdown", ".txt"},
    SourceKind.COMMIT: {".json", ".txt"},
    SourceKind.PULL_REQUEST: {".json", ".txt"},
    SourceKind.DEPLOYMENT: {".json", ".txt", ".yaml", ".yml"},
}


class ContentIntakeError(Exception):
    pass


class EmptyContentError(ContentIntakeError):
    pass


class ContentTooLargeError(ContentIntakeError):
    pass


class UnsupportedContentError(ContentIntakeError):
    pass


class InvalidFilenameError(ContentIntakeError):
    pass


class InvalidTextContentError(ContentIntakeError):
    pass


class SourceNotFoundError(ContentIntakeError):
    pass


class ContentPersistenceError(ContentIntakeError):
    pass


@dataclass(frozen=True)
class ContentIntakeResult:
    source_version: SourceVersion
    content_blob: ContentBlob
    duplicate: bool


def normalize_filename(filename: str) -> str:
    if not filename or any(ord(character) < 32 for character in filename):
        raise InvalidFilenameError("Filename is missing or contains control characters.")
    normalized = filename.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts or len(path.parts) != 1 or path.name in {"", ".", ".."}:
        raise InvalidFilenameError("Filename must be a safe basename without path components.")
    return path.name


def _validate_extension(filename: str, source_kind: SourceKind) -> None:
    extension = Path(filename).suffix.lower()
    if extension not in KIND_EXTENSIONS[source_kind]:
        raise UnsupportedContentError(f"Extension '{extension}' is not supported for source kind '{source_kind.value}'.")


def _validate_text(path: Path) -> None:
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    try:
        with path.open("rb") as content:
            while chunk := content.read(STREAM_CHUNK_SIZE):
                if b"\x00" in chunk:
                    raise InvalidTextContentError("Text-oriented source contains binary null bytes.")
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
    except UnicodeDecodeError as error:
        raise InvalidTextContentError("Text-oriented source must contain valid UTF-8 content.") from error


def _stage_stream(stream: BinaryIO, max_size_bytes: int) -> tuple[Path, str, int]:
    digest = hashlib.sha256()
    size = 0
    descriptor, name = tempfile.mkstemp(suffix=".intake")
    path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as staged:
            while True:
                chunk = stream.read(STREAM_CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_size_bytes:
                    raise ContentTooLargeError(f"Content exceeds the {max_size_bytes}-byte limit.")
                digest.update(chunk)
                staged.write(chunk)
        if size == 0:
            raise EmptyContentError("Content cannot be empty.")
        return path, digest.hexdigest(), size
    except Exception:
        path.unlink(missing_ok=True)
        raise


def ingest_source_content(
    session: Session,
    storage: BlobStorage,
    source_id: UUID,
    filename: str,
    stream: BinaryIO,
    *,
    max_size_bytes: int = DEFAULT_MAX_SIZE_BYTES,
    branch: str | None = None,
    commit_sha: str | None = None,
    service: str | None = None,
    environment: str | None = None,
    source_created_at: datetime | None = None,
    source_modified_at: datetime | None = None,
    extra_metadata: dict | None = None,
) -> ContentIntakeResult:
    safe_name = normalize_filename(filename)
    source = session.get(Source, source_id)
    if source is None:
        raise SourceNotFoundError("Source not found.")
    _validate_extension(safe_name, source.source_kind)
    staged_path, content_hash, size_bytes = _stage_stream(stream, max_size_bytes)
    storage_key = f"blobs/sha256/{content_hash[:2]}/{content_hash}"
    stored_new_blob = False
    try:
        _validate_text(staged_path)
        existing_version = session.scalar(select(SourceVersion).where(
            SourceVersion.source_id == source.id,
            SourceVersion.content_hash == content_hash,
        ))
        if existing_version is not None:
            blob = session.get(ContentBlob, existing_version.content_blob_hash)
            if blob is None:
                raise ContentPersistenceError("Existing source version has no content blob.")
            return ContentIntakeResult(existing_version, blob, True)

        blob = session.get(ContentBlob, content_hash)
        if blob is None:
            if not storage.exists(storage_key):
                storage.put(storage_key, staged_path)
                stored_new_blob = True
            blob = ContentBlob(content_hash=content_hash, storage_key=storage_key, size_bytes=size_bytes)
            session.add(blob)
            session.flush()

        version_number = (session.scalar(select(func.max(SourceVersion.version_number)).where(
            SourceVersion.source_id == source.id
        )) or 0) + 1
        version = SourceVersion(
            source_id=source.id,
            version_number=version_number,
            content_hash=content_hash,
            blob_reference=blob.storage_key,
            content_blob_hash=blob.content_hash,
            original_name=safe_name,
            original_path=source.locator,
            branch=branch,
            commit_sha=commit_sha,
            service=service,
            environment=environment,
            source_created_at=source_created_at,
            source_modified_at=source_modified_at,
            extra_metadata=extra_metadata or {},
            ingestion_state=IngestionState.PENDING,
        )
        session.add(version)
        session.flush()
        source.current_version = version
        session.commit()
        return ContentIntakeResult(version, blob, False)
    except (ContentIntakeError, StorageError):
        session.rollback()
        if stored_new_blob:
            storage.delete(storage_key)
        raise
    except (IntegrityError, SQLAlchemyError) as error:
        session.rollback()
        if stored_new_blob:
            storage.delete(storage_key)
        raise ContentPersistenceError("Content metadata could not be persisted.") from error
    finally:
        staged_path.unlink(missing_ok=True)
