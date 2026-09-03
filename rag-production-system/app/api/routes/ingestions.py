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
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.errors()) from error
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
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.errors()) from error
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
