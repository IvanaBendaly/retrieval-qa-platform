from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Repository, Workspace
from app.schemas.domain import RepositoryCreate, WorkspaceCreate


class DomainConflictError(Exception):
    pass


class WorkspaceNotFoundError(Exception):
    pass


class DomainPersistenceError(Exception):
    pass


def _commit(session: Session, entity):
    try:
        session.add(entity)
        session.commit()
        session.refresh(entity)
        return entity
    except IntegrityError as error:
        session.rollback()
        raise DomainConflictError("The requested identity already exists or violates a relationship constraint.") from error
    except SQLAlchemyError as error:
        session.rollback()
        raise DomainPersistenceError("The domain database operation failed.") from error


def create_workspace(session: Session, data: WorkspaceCreate) -> Workspace:
    return _commit(session, Workspace(name=data.name, description=data.description))


def create_repository(session: Session, data: RepositoryCreate) -> Repository:
    try:
        workspace = session.scalar(select(Workspace).where(Workspace.id == data.workspace_id))
    except SQLAlchemyError as error:
        session.rollback()
        raise DomainPersistenceError("The domain database operation failed.") from error
    if workspace is None:
        raise WorkspaceNotFoundError("Workspace not found.")
    return _commit(session, Repository(
        workspace_id=data.workspace_id,
        provider=data.provider,
        canonical_url=str(data.canonical_url),
        owner=data.owner,
        name=data.name,
        default_branch=data.default_branch,
        external_repository_id=data.external_repository_id,
        last_synced_commit_sha=data.last_synced_commit_sha,
    ))

def find_workspace(session: Session, id: UUID) -> Workspace:
    try:
        workspace= session.get(Workspace, id)
    except SQLAlchemyError as error :
        raise DomainPersistenceError(
            "The domain database op failed"
        ) from error
    if workspace is None:
        raise WorkspaceNotFoundError( " Workspace not found")
    return workspace