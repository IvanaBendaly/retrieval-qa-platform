from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.domain import get_session
from app.repositories.domain_repo import DomainConflictError, DomainPersistenceError, create_workspace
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
