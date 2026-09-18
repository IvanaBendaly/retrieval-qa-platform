from uuid import UUID
from sqlalchemy import select
from app.db.models import Repository, RepositoryProvider
from app.schemas.ingestion import IngestionRunRead
from app.services.github_import import get_github_client, import_repository
from app.storage.dependencies import get_blob_storage
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.domain import get_session
from app.repositories.domain_repo import (
    DomainConflictError, DomainPersistenceError, WorkspaceNotFoundError, create_repository,
)
from app.schemas.domain import RepositoryCreate, RepositoryRead

router = APIRouter()


@router.post("", response_model=RepositoryRead, status_code=status.HTTP_201_CREATED)
def repository_create(payload: RepositoryCreate, session: Session = Depends(get_session)):
    try:
        return create_repository(session, payload)
    except WorkspaceNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except DomainConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except DomainPersistenceError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error




@router.get("", response_model=list[RepositoryRead])
def repository_list(workspace_id: UUID, session: Session = Depends(get_session)):
    return list(session.scalars(select(Repository).where(Repository.workspace_id == workspace_id).limit(1000)))


@router.post("/{repository_id}/import", response_model=IngestionRunRead)
def github_import(repository_id: UUID, session: Session = Depends(get_session),
                  storage=Depends(get_blob_storage), client=Depends(get_github_client)):
    repository = session.get(Repository, repository_id)
    if repository is None:
        raise HTTPException(404, "Repository not found.")
    if repository.provider != RepositoryProvider.GITHUB:
        raise HTTPException(422, "Only public GitHub import is supported.")
    return import_repository(session, storage, repository, client)
