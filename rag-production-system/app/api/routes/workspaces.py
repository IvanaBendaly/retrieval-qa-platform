from sqlalchemy import select
from app.db.models import Workspace

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.domain import get_session
from app.repositories.domain_repo import DomainConflictError, DomainPersistenceError, WorkspaceNotFoundError, create_workspace, find_workspace
from app.schemas.domain import WorkspaceCreate, WorkspaceRead

router = APIRouter()


@router.post("", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
def workspace_create(payload: WorkspaceCreate, session: Session = Depends(get_session)):
    try:
        return create_workspace(session, payload)
    except DomainConflictError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except DomainPersistenceError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error

@router.get("/{id}", response_model=WorkspaceRead, status_code=status.HTTP_200_OK)
def workspace_fetch_by_id(id: UUID, session: Session = Depends(get_session) ):
    try:
        return find_workspace(session, id)
    except WorkspaceNotFoundError as error:
        raise HTTPException(
            status_code= status.HTTP_404_NOT_FOUND,
            detail= str(error)
        )
    except DomainPersistenceError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error



@router.get("", response_model=list[WorkspaceRead])
def workspace_list(session: Session = Depends(get_session)):
    return list(session.scalars(select(Workspace).order_by(Workspace.name).limit(1000)))
