from io import BytesIO
from pathlib import PurePosixPath
from typing import BinaryIO, Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    IngestionItem, IngestionItemStatus, IngestionMode, IngestionRun,
    IngestionRunStatus, Repository, Source, SourceKind, Workspace, utc_now,
)
from app.schemas.ingestion import FileCandidate, StructuredRecord
from app.services.content_intake_service import (
    ContentIntakeError, ContentPersistenceError, ContentTooLargeError,
    EmptyContentError, InvalidFilenameError, InvalidTextContentError,
    SourceNotFoundError, UnsupportedContentError, ingest_source_content,
)
from app.storage.base import BlobStorage, StorageError


class IngestionOwnershipError(Exception):
    pass


class IngestionPersistenceError(Exception):
    pass


class SourceClassificationError(ContentIntakeError):
    pass


FILE_SOURCE_KINDS = {
    SourceKind.CODE, SourceKind.TEST, SourceKind.DOCUMENTATION, SourceKind.LOG,
    SourceKind.STACK_TRACE, SourceKind.INCIDENT, SourceKind.RUNBOOK,
}
CODE_EXTENSIONS = {
    ".c", ".cc", ".cpp", ".cs", ".go", ".h", ".html", ".java", ".js",
    ".jsx", ".py", ".rb", ".rs", ".sh", ".sql", ".ts", ".tsx",
}
TEST_NAME_MARKERS = ("test_", "_test.", ".test.", ".spec.")


def classify_repository_file(locator: str) -> SourceKind:
    path = PurePosixPath(locator.replace("\\", "/"))
    name = path.name.lower()
    parts = {part.lower() for part in path.parts[:-1]}
    suffix = path.suffix.lower()
    if suffix in CODE_EXTENSIONS:
        if parts.intersection({"test", "tests", "spec", "specs", "__tests__"}) or any(
            marker in name for marker in TEST_NAME_MARKERS
        ):
            return SourceKind.TEST
        return SourceKind.CODE
    if suffix == ".log":
        return SourceKind.LOG
    if suffix == ".trace" or "stacktrace" in name or "stack_trace" in name:
        return SourceKind.STACK_TRACE
    if suffix in {".md", ".markdown"}:
        if parts.intersection({"runbook", "runbooks"}) or "runbook" in name:
            return SourceKind.RUNBOOK
        if parts.intersection({"incident", "incidents", "postmortem", "postmortems"}):
            return SourceKind.INCIDENT
        return SourceKind.DOCUMENTATION
    if suffix == ".txt":
        return SourceKind.DOCUMENTATION
    raise SourceClassificationError("Source kind could not be determined safely; provide an explicit source_kind.")


def validate_ownership(session: Session, workspace_id: UUID, repository_id: UUID | None) -> None:
    try:
        if session.get(Workspace, workspace_id) is None:
            raise IngestionOwnershipError("Workspace not found.")
        if repository_id is not None:
            repository = session.get(Repository, repository_id)
            if repository is None or repository.workspace_id != workspace_id:
                raise IngestionOwnershipError("Repository does not belong to the workspace.")
    except SQLAlchemyError as error:
        session.rollback()
        raise IngestionPersistenceError("Could not validate ingestion ownership.") from error


def _create_run(
    session: Session, workspace_id: UUID, repository_id: UUID | None,
    mode: IngestionMode, locators: Iterable[str],
) -> IngestionRun:
    run = IngestionRun(workspace_id=workspace_id, repository_id=repository_id, mode=mode)
    run.items = [IngestionItem(candidate_locator=locator) for locator in locators]
    run.total_items = len(run.items)
    try:
        session.add(run)
        session.commit()
        return run
    except SQLAlchemyError as error:
        session.rollback()
        raise IngestionPersistenceError("Could not create the ingestion run.") from error


def _get_or_create_source(
    session: Session, workspace_id: UUID, repository_id: UUID | None,
    source_kind: SourceKind, locator: str,
) -> Source:
    repository_filter = (
        Source.repository_id.is_(None) if repository_id is None else Source.repository_id == repository_id
    )
    source = session.scalar(select(Source).where(
        Source.workspace_id == workspace_id,
        repository_filter,
        Source.source_kind == source_kind,
        Source.locator == locator,
    ))
    if source is None:
        source = Source(
            workspace_id=workspace_id, repository_id=repository_id,
            source_kind=source_kind, locator=locator,
        )
        session.add(source)
        session.flush()
    if source.deleted_at is not None:
        source.deleted_at = None
        source.current_version_id = None
        session.flush()
    return source


def _error_details(error: Exception) -> tuple[str, str]:
    if type(error).__name__ == "GitHubError":
        return "GITHUB_ERROR", str(error)[:2000]
    if isinstance(error, OSError):
        return "IO_ERROR", "Content could not be read or stored; retry the item."
    if isinstance(error, SourceClassificationError):
        return "UNKNOWN_FILE_TYPE", str(error)
    if isinstance(error, UnsupportedContentError):
        return "UNSUPPORTED_FILE", str(error)
    if isinstance(error, EmptyContentError):
        return "EMPTY_CONTENT", str(error)
    if isinstance(error, ContentTooLargeError):
        return "CONTENT_TOO_LARGE", str(error)
    if isinstance(error, InvalidFilenameError):
        return "INVALID_FILENAME", str(error)
    if isinstance(error, InvalidTextContentError):
        return "CORRUPTED_CONTENT", str(error)
    if isinstance(error, SourceNotFoundError):
        return "SOURCE_NOT_FOUND", str(error)
    if isinstance(error, StorageError):
        return "BLOB_STORAGE_UNAVAILABLE", str(error)
    if isinstance(error, ContentPersistenceError):
        return "METADATA_PERSISTENCE_ERROR", str(error)
    if isinstance(error, ContentIntakeError):
        return type(error).__name__.removesuffix("Error").upper(), str(error)
    return "INGESTION_ERROR", "The ingestion item could not be persisted."


def _complete_item(
    session: Session, item_id: UUID, *, status: IngestionItemStatus,
    source_id: UUID | None = None, source_version_id: UUID | None = None,
    error: Exception | None = None, outcome: str | None = None,
) -> None:
    item = session.get(IngestionItem, item_id)
    if item is None:
        raise IngestionPersistenceError("Ingestion item disappeared during processing.")
    item.outcome = outcome
    item.error_code = None
    item.failure_reason = None
    item.status = status
    item.source_id = source_id
    item.source_version_id = source_version_id
    item.completed_at = utc_now()
    if error is not None:
        item.error_code, item.failure_reason = _error_details(error)
    try:
        session.commit()
    except SQLAlchemyError as database_error:
        session.rollback()
        raise IngestionPersistenceError("Could not update the ingestion item.") from database_error


def _finish_run(session: Session, run_id: UUID) -> IngestionRun:
    run = session.scalar(select(IngestionRun).options(selectinload(IngestionRun.items)).where(IngestionRun.id == run_id))
    if run is None:
        raise IngestionPersistenceError("Ingestion run disappeared during processing.")
    run.succeeded_items = sum(item.status == IngestionItemStatus.SUCCEEDED for item in run.items)
    run.duplicate_items = sum(item.status == IngestionItemStatus.DUPLICATE for item in run.items)
    run.failed_items = sum(item.status == IngestionItemStatus.FAILED for item in run.items)
    run.summary = {key: sum(item.outcome == key for item in run.items)
                   for key in ("added", "changed", "unchanged")}
    run.summary["failed"] = run.failed_items
    if any(item.status in {IngestionItemStatus.PENDING, IngestionItemStatus.PROCESSING} for item in run.items):
        run.status = IngestionRunStatus.PROCESSING
        run.completed_at = None
        session.commit()
        return run
    if run.total_items and run.failed_items == run.total_items:
        run.status = IngestionRunStatus.FAILED
    elif run.failed_items:
        run.status = IngestionRunStatus.PARTIAL
    else:
        run.status = IngestionRunStatus.COMPLETED
    run.completed_at = utc_now()
    try:
        session.commit()
        session.refresh(run)
        return run
    except SQLAlchemyError as error:
        session.rollback()
        raise IngestionPersistenceError("Could not finalize the ingestion run.") from error


def ingest_files(
    session: Session, storage: BlobStorage, workspace_id: UUID, repository_id: UUID | None,
    candidates: list[tuple[FileCandidate, str, BinaryIO]], *, mode: IngestionMode | None = None, retry_item: IngestionItem | None = None,
    extra_metadata: dict | None = None,
) -> IngestionRun:
    validate_ownership(session, workspace_id, repository_id)
    mode = mode or (IngestionMode.SINGLE if len(candidates) == 1 else IngestionMode.BATCH)
    if not 1 <= len(candidates) <= 1000:
        raise ContentIntakeError("Supply between 1 and 1000 files.")
    run = retry_item.run if retry_item else _create_run(session, workspace_id, repository_id, mode, (candidate.locator for candidate, _, _ in candidates))
    items = [retry_item] if retry_item else run.items
    for item, (candidate, filename, stream) in zip(items, candidates, strict=True):
        try:
            item.candidate_data = candidate.model_dump(mode="json", exclude_none=True)
            item.status = IngestionItemStatus.PROCESSING
            item.processing_started_at = utc_now()
            item.completed_at = None
            session.commit()
            source_kind = candidate.source_kind or classify_repository_file(candidate.locator)
            if source_kind not in FILE_SOURCE_KINDS:
                raise UnsupportedContentError(f"Source kind '{source_kind.value}' requires structured JSON intake.")
            source = _get_or_create_source(session, workspace_id, repository_id, source_kind, candidate.locator)
            had_version = source.current_version_id is not None
            result = ingest_source_content(
                session, storage, source.id, filename, stream,
                branch=candidate.branch, commit_sha=candidate.commit_sha,
                service=candidate.service, environment=candidate.environment,
                source_created_at=candidate.source_created_at,
                source_modified_at=candidate.source_modified_at,
                extra_metadata=extra_metadata,
            )
            item_status = IngestionItemStatus.DUPLICATE if result.duplicate else IngestionItemStatus.SUCCEEDED
            _complete_item(
                session, item.id, status=item_status, source_id=source.id,
                source_version_id=result.source_version.id,
                outcome="unchanged" if result.duplicate else ("changed" if had_version else "added"),
            )
        except Exception as error:
            session.rollback()
            _complete_item(session, item.id, status=IngestionItemStatus.FAILED, error=error)
    return _finish_run(session, run.id)


def ingest_records(
    session: Session, storage: BlobStorage, workspace_id: UUID, repository_id: UUID | None,
    records: list[StructuredRecord], *, mode: IngestionMode | None = None, retry_item: IngestionItem | None = None,
) -> IngestionRun:
    validate_ownership(session, workspace_id, repository_id)
    mode = mode or (IngestionMode.SINGLE if len(records) == 1 else IngestionMode.BATCH)
    if not 1 <= len(records) <= 1000:
        raise ContentIntakeError("Supply between 1 and 1000 records.")
    run = retry_item.run if retry_item else _create_run(session, workspace_id, repository_id, mode, (record.locator for record in records))
    items = [retry_item] if retry_item else run.items
    for item, record in zip(items, records, strict=True):
        try:
            item.candidate_data = {"record": record.model_dump(mode="json", exclude_none=True)}
            item.status = IngestionItemStatus.PROCESSING
            item.processing_started_at = utc_now()
            item.completed_at = None
            session.commit()
            source = _get_or_create_source(
                session, workspace_id, repository_id, record.source_kind, record.locator,
            )
            had_version = source.current_version_id is not None
            content = record.model_dump_json(exclude_none=True, exclude={
                "locator", "branch", "commit_sha", "service", "environment",
                "source_created_at", "source_modified_at",
            }).encode("utf-8")
            metadata = record.model_dump(
                mode="json", exclude_none=True,
                exclude={
                    "source_kind", "locator", "branch", "commit_sha", "service", "environment",
                    "source_created_at", "source_modified_at",
                },
            )
            commit_sha = getattr(record, "sha", None) or record.commit_sha
            result = ingest_source_content(
                session, storage, source.id, f"{record.source_kind.value}.json", BytesIO(content),
                branch=record.branch, commit_sha=commit_sha, service=record.service,
                environment=record.environment, source_created_at=record.source_created_at,
                source_modified_at=record.source_modified_at, extra_metadata=metadata,
            )
            item_status = IngestionItemStatus.DUPLICATE if result.duplicate else IngestionItemStatus.SUCCEEDED
            _complete_item(
                session, item.id, status=item_status, source_id=source.id,
                source_version_id=result.source_version.id,
                outcome="unchanged" if result.duplicate else ("changed" if had_version else "added"),
            )
        except Exception as error:
            session.rollback()
            _complete_item(session, item.id, status=IngestionItemStatus.FAILED, error=error)
    return _finish_run(session, run.id)
