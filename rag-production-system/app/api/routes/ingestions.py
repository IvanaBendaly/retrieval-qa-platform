from sqlalchemy import select
from app.db.models import IngestionRun
from sqlalchemy import update
from app.db.models import IngestionItem, IngestionItemStatus, IngestionRunStatus, utc_now
from app.db.models import IngestionItem
from pydantic import TypeAdapter
from app.schemas.ingestion import StructuredRecord
from datetime import timedelta, timezone
from app.db.models import IngestionItemStatus, IngestionRunStatus
from app.services.ingestion_service import _finish_run
from io import BytesIO
from pathlib import PurePosixPath
from app.db.models import IngestionItem, IngestionItemStatus
from app.services.ingestion_service import _complete_item, _finish_run

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.domain import get_session
from app.db.models import IngestionMode, SourceKind
from app.schemas.ingestion import (
    BatchFileManifest, BatchRecordIngestionRequest, FileCandidate,
    IngestionRunRead, RecordIngestionRequest,
)
from app.services.ingestion_service import (
    IngestionOwnershipError, IngestionPersistenceError, ingest_files, ingest_records,
)
from app.storage.base import BlobStorage
from app.storage.dependencies import get_blob_storage


router = APIRouter()


def _map_service_error(error: Exception) -> HTTPException:
    if isinstance(error, IngestionOwnershipError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(error))
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error))


@router.post("/records", response_model=IngestionRunRead, status_code=status.HTTP_201_CREATED)
def record_ingest(
    payload: RecordIngestionRequest,
    session: Session = Depends(get_session),
    storage: BlobStorage = Depends(get_blob_storage),
):
    try:
        return ingest_records(
            session, storage, payload.workspace_id, payload.repository_id, [payload.item],
            mode=IngestionMode.SINGLE,
        )
    except (IngestionOwnershipError, IngestionPersistenceError) as error:
        raise _map_service_error(error) from error


@router.post("/records/batch", response_model=IngestionRunRead, status_code=status.HTTP_201_CREATED)
def record_batch_ingest(
    payload: BatchRecordIngestionRequest,
    session: Session = Depends(get_session),
    storage: BlobStorage = Depends(get_blob_storage),
):
    try:
        return ingest_records(
            session, storage, payload.workspace_id, payload.repository_id, payload.items,
            mode=IngestionMode.BATCH,
        )
    except (IngestionOwnershipError, IngestionPersistenceError) as error:
        raise _map_service_error(error) from error


@router.post("/files", response_model=IngestionRunRead, status_code=status.HTTP_201_CREATED)
def file_ingest(
    workspace_id: UUID = Form(),
    locator: str = Form(),
    file: UploadFile = File(),
    repository_id: UUID | None = Form(default=None),
    source_kind: SourceKind | None = Form(default=None),
    branch: str | None = Form(default=None),
    commit_sha: str | None = Form(default=None),
    service: str | None = Form(default=None),
    environment: str | None = Form(default=None),
    source_created_at: datetime | None = Form(default=None),
    source_modified_at: datetime | None = Form(default=None),
    session: Session = Depends(get_session),
    storage: BlobStorage = Depends(get_blob_storage),
):
    try:
        candidate = FileCandidate(
            locator=locator, source_kind=source_kind, branch=branch, commit_sha=commit_sha,
            service=service, environment=environment, source_created_at=source_created_at,
            source_modified_at=source_modified_at,
        )
        return ingest_files(
            session, storage, workspace_id, repository_id,
            [(candidate, file.filename or "", file.file)],
            mode=IngestionMode.SINGLE,
        )
    except ValidationError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.errors(include_context=False)) from error
    except (IngestionOwnershipError, IngestionPersistenceError) as error:
        raise _map_service_error(error) from error


@router.post("/files/batch", response_model=IngestionRunRead, status_code=status.HTTP_201_CREATED)
def file_batch_ingest(
    manifest: str = Form(),
    files: list[UploadFile] = File(),
    session: Session = Depends(get_session),
    storage: BlobStorage = Depends(get_blob_storage),
):
    try:
        parsed = BatchFileManifest.model_validate_json(manifest)
    except ValidationError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.errors(include_context=False)) from error
    if len(parsed.items) != len(files):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The manifest must contain exactly one item for each uploaded file, in the same order.",
        )
    candidates = [
        (candidate, upload.filename or "", upload.file)
        for candidate, upload in zip(parsed.items, files, strict=True)
    ]
    try:
        return ingest_files(
            session, storage, parsed.workspace_id, parsed.repository_id, candidates,
            mode=IngestionMode.BATCH,
        )
    except (IngestionOwnershipError, IngestionPersistenceError) as error:
        raise _map_service_error(error) from error


@router.get("", response_model=list[IngestionRunRead])
def list_runs(workspace_id: UUID, session: Session = Depends(get_session)):
    return list(session.scalars(select(IngestionRun).where(IngestionRun.workspace_id == workspace_id)
                               .order_by(IngestionRun.started_at.desc()).limit(100)))


@router.get("/{run_id}", response_model=IngestionRunRead)
def get_run(run_id: UUID, session: Session = Depends(get_session)):
    run = session.get(IngestionRun, run_id)
    if run is None:
        raise HTTPException(404, "Ingestion run not found.")
    return run


def claim_retry(session, run_id, item_id):
    item = session.get(IngestionItem, item_id)
    if item is None or item.run_id != run_id:
        raise HTTPException(404, "Ingestion item not found.")
    changed = session.execute(update(IngestionItem).where(
        IngestionItem.id == item_id, IngestionItem.status == IngestionItemStatus.FAILED,
    ).values(status=IngestionItemStatus.PROCESSING, attempt_count=IngestionItem.attempt_count + 1,
             processing_started_at=utc_now(), completed_at=None))
    if changed.rowcount != 1:
        session.rollback()
        raise HTTPException(409, "Only failed items can be retried.")
    item.run.status = IngestionRunStatus.PROCESSING
    item.run.completed_at = None
    session.commit()
    session.refresh(item)
    return item


@router.post("/{run_id}/items/{item_id}/retry/file", response_model=IngestionRunRead)
def retry_file(run_id: UUID, item_id: UUID, file: UploadFile = File(), source_kind: SourceKind | None = Form(default=None),
               session: Session = Depends(get_session), storage: BlobStorage = Depends(get_blob_storage)):
    original = session.get(IngestionItem, item_id)
    if original is None or original.run_id != run_id:
        raise HTTPException(404, "Ingestion item not found.")
    if "record" in original.candidate_data:
        raise HTTPException(409, "Use the record retry endpoint.")
    candidate = FileCandidate.model_validate(original.candidate_data)
    if source_kind is not None:
        candidate.source_kind = source_kind
    item = claim_retry(session, run_id, item_id)
    return ingest_files(session, storage, item.run.workspace_id, item.run.repository_id,
                        [(candidate, file.filename or "", file.file)], retry_item=item)


@router.post("/{run_id}/items/{item_id}/retry/record", response_model=IngestionRunRead)
def retry_record(run_id: UUID, item_id: UUID, session: Session = Depends(get_session),
                 storage: BlobStorage = Depends(get_blob_storage)):
    original = session.get(IngestionItem, item_id)
    if original is None or original.run_id != run_id:
        raise HTTPException(404, "Ingestion item not found.")
    if "record" not in original.candidate_data:
        raise HTTPException(409, "Use the file retry endpoint and resubmit file bytes.")
    record = TypeAdapter(StructuredRecord).validate_python(original.candidate_data["record"])
    item = claim_retry(session, run_id, item_id)
    return ingest_records(session, storage, item.run.workspace_id, item.run.repository_id,
                          [record], retry_item=item)


@router.post("/{run_id}/recover", response_model=IngestionRunRead)
def recover_run(run_id: UUID, session: Session = Depends(get_session)):
    run = get_run(run_id, session)
    latest_start = max([run.started_at] + [item.processing_started_at for item in run.items if item.processing_started_at])
    if run.status != IngestionRunStatus.PROCESSING or datetime.now(timezone.utc) - latest_start < timedelta(hours=1):
        raise HTTPException(409, "Only processing runs older than one hour can be recovered.")
    for item in run.items:
        if item.status in {IngestionItemStatus.PENDING, IngestionItemStatus.PROCESSING}:
            item.status = IngestionItemStatus.FAILED
            item.outcome = None
            item.error_code = "INTERRUPTED"
            item.failure_reason = "Operation interrupted; retry this item with its original content."
            item.completed_at = datetime.now(timezone.utc)
    session.commit()
    return _finish_run(session, run.id)


from app.services.github_import import get_github_client


@router.post("/{run_id}/items/{item_id}/retry/github", response_model=IngestionRunRead)
def retry_github(run_id: UUID, item_id: UUID, session: Session = Depends(get_session),
                 storage: BlobStorage = Depends(get_blob_storage), client=Depends(get_github_client)):
    original = session.get(IngestionItem, item_id)
    if original is None or original.run_id != run_id:
        raise HTTPException(404, "Ingestion item not found.")
    sha = original.candidate_data.get("github_blob_sha")
    if not sha:
        raise HTTPException(409, "This item is not a GitHub import.")
    candidate = FileCandidate.model_validate(original.candidate_data)
    item = claim_retry(session, run_id, item_id)
    try:
        content = client.blob(item.run.repository, sha)
        result = ingest_files(session, storage, item.run.workspace_id, item.run.repository_id,
            [(candidate, PurePosixPath(candidate.locator).name, BytesIO(content))], retry_item=item,
            extra_metadata={"origin": "github", "git_blob_sha": sha,
                            "repository_url": item.run.repository.canonical_url})
        item.candidate_data = {**item.candidate_data, "github_blob_sha": sha}
        session.commit()
        return result
    except Exception as error:
        session.rollback()
        _complete_item(session, item.id, status=IngestionItemStatus.FAILED, error=error)
        return _finish_run(session, run_id)
