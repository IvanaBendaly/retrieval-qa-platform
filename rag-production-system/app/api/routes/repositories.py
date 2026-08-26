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
