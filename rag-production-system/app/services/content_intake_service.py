import hashlib
import codecs
import os
import tempfile
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import ContentBlob, IngestionState, Source, SourceKind, SourceVersion, SourceEvent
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
    if not filename or any(ord(character) < 32 or character in ":<>|?*" for character in filename):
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
    nonblank = False
    try:
        with path.open("rb") as content:
            while chunk := content.read(STREAM_CHUNK_SIZE):
                if b"\x00" in chunk:
                    raise InvalidTextContentError("Text-oriented source contains binary null bytes.")
                nonblank = bool(decoder.decode(chunk).strip()) or nonblank
            nonblank = bool(decoder.decode(b"", final=True).strip()) or nonblank
        if not nonblank:
            raise EmptyContentError("Content cannot be blank.")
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
    if source is None or source.deleted_at is not None:
        raise SourceNotFoundError("Source not found.")
    _validate_extension(safe_name, source.source_kind)
    staged_path, content_hash, size_bytes = _stage_stream(stream, max_size_bytes)
    storage_key = f"blobs/sha256/{content_hash[:2]}/{content_hash}"
    stored_new_blob = False
    try:
        _validate_text(staged_path)
        if Path(safe_name).suffix.lower() == ".json":
            try:
                with staged_path.open(encoding="utf-8-sig") as reader:
                    record = json.load(reader)
                if not isinstance(record, (dict, list)) or not record:
                    raise ValueError()
            except (ValueError, RecursionError) as error:
                raise InvalidTextContentError("JSON evidence must be a nonempty JSON object or array.") from error
        existing_version = session.scalar(select(SourceVersion).where(
            SourceVersion.id == source.current_version_id,
            SourceVersion.content_hash == content_hash,
        ))
        if existing_version is not None:
            blob = session.get(ContentBlob, existing_version.content_blob_hash)
            if blob is None:
                raise ContentPersistenceError("Existing source version has no content blob.")
            if not storage.exists(blob.storage_key):
                storage.put(blob.storage_key, staged_path)
            return ContentIntakeResult(existing_version, blob, True)

        blob = session.get(ContentBlob, content_hash)
        if blob is None:
            # Claim the database identity before publishing bytes. A competing writer
            # cannot adopt a blob that this transaction may still need to remove.
            blob = ContentBlob(content_hash=content_hash, storage_key=storage_key, size_bytes=size_bytes)
            session.add(blob)
            session.flush()
            if not storage.exists(storage_key):
                storage.put(storage_key, staged_path)
                stored_new_blob = True

        if not storage.exists(blob.storage_key):
            storage.put(blob.storage_key, staged_path)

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
        expected_generation = source.generation
        changed = session.execute(update(Source).where(
            Source.id == source.id, Source.generation == expected_generation,
            Source.deleted_at.is_(None),
        ).values(current_version_id=version.id, generation=expected_generation + 1),
            execution_options={"synchronize_session": False})
        if changed.rowcount != 1:
            raise ContentPersistenceError("Source changed concurrently; retry ingestion.")
        session.add(SourceEvent(source_id=source.id, version_id=version.id,
                                generation=expected_generation + 1, action="updated"))
        session.commit()
        session.expire(source)
        return ContentIntakeResult(version, blob, False)
    except (ContentIntakeError, StorageError):
        try:
            if stored_new_blob:
                storage.delete(storage_key)
        finally:
            session.rollback()
        raise
    except (IntegrityError, SQLAlchemyError) as error:
        try:
            if stored_new_blob:
                storage.delete(storage_key)
        finally:
            session.rollback()
        raise ContentPersistenceError("Content metadata could not be persisted.") from error
    finally:
        staged_path.unlink(missing_ok=True)
