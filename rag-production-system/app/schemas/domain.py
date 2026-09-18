from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.db.models import RepositoryProvider


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, min_length=1, max_length=255)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Workspace name cannot be blank.")
        return value


class WorkspaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    description: str | None
    id: UUID
    name: str
    created_at: datetime
    updated_at: datetime


class RepositoryCreate(BaseModel):
    workspace_id: UUID
    provider: RepositoryProvider
    canonical_url: HttpUrl
    owner: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    default_branch: str = Field(min_length=1, max_length=255)
    external_repository_id: str = Field(min_length=1, max_length=255)
    last_synced_commit_sha: str | None = Field(default=None, min_length=7, max_length=64)


    @field_validator("owner", "name", "default_branch", "external_repository_id")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Repository identity fields cannot be blank.")
        return value


class RepositoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workspace_id: UUID
    provider: RepositoryProvider
    canonical_url: str
    owner: str
    name: str
    default_branch: str
    external_repository_id: str
    last_synced_commit_sha: str | None
    created_at: datetime
    updated_at: datetime
