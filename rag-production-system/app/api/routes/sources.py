from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.domain import get_session
from app.db.models import Source, SourceEvent, SourceVersion
from app.services.source_lifecycle import change_source
from app.storage.base import BlobStorage
from app.storage.dependencies import get_blob_storage

router = APIRouter()


def source_read(source: Source) -> dict:
    result = {column.key: getattr(source, column.key) for column in Source.__table__.columns}
    version = source.current_version
    result["processing_status"] = version.ingestion_state if version else "pending"
    result["failure_reason"] = version.failure_reason if version else None
    return result


def get_source(session: Session, source_id: UUID) -> Source:
    source = session.get(Source, source_id)
    if source is None or source.deleted_at is not None:
        raise HTTPException(404, "Source not found.")
    return source


@router.get("")
def list_sources(workspace_id: UUID, repository_id: UUID | None = None,
                 offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=1000),
                 session: Session = Depends(get_session)):
    query = select(Source).where(Source.workspace_id == workspace_id, Source.deleted_at.is_(None))
    if repository_id:
        query = query.where(Source.repository_id == repository_id)
    return [source_read(source) for source in session.scalars(query.order_by(Source.id).offset(offset).limit(limit))]


@router.get("/events")
def events(after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=1000),
           session: Session = Depends(get_session)):
    return list(session.scalars(select(SourceEvent).where(SourceEvent.id > after).order_by(SourceEvent.id).limit(limit)))


@router.get("/{source_id}")
def source_detail(source_id: UUID, session: Session = Depends(get_session)):
    return source_read(get_source(session, source_id))


@router.get("/{source_id}/versions")
def versions(source_id: UUID, session: Session = Depends(get_session)):
    get_source(session, source_id)
    return list(session.scalars(select(SourceVersion).where(SourceVersion.source_id == source_id)
                               .order_by(SourceVersion.version_number)))


@router.get("/{source_id}/raw")
def raw(source_id: UUID, version_id: UUID | None = None,
        session: Session = Depends(get_session), storage: BlobStorage = Depends(get_blob_storage)):
    source = get_source(session, source_id)
    version = session.get(SourceVersion, version_id or source.current_version_id)
    if version is None or version.source_id != source.id or version.content_blob is None:
        raise HTTPException(404, "Source version content not found.")
    with storage.open(version.content_blob.storage_key) as content:
        return Response(content.read(), media_type="text/plain", headers={"X-Content-Type-Options": "nosniff"})


@router.delete("/{source_id}", status_code=204)
def delete(source_id: UUID, session: Session = Depends(get_session)):
    source = session.get(Source, source_id)
    if source is None:
        raise HTTPException(404, "Source not found.")
    if source.deleted_at is None:
        change_source(session, source, "deleted")


@router.post("/{source_id}/refresh")
def refresh(source_id: UUID, session: Session = Depends(get_session)):
    source = get_source(session, source_id)
    change_source(session, source, "refresh")
    return source_read(source)
