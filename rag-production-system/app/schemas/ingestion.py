from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.db.models import (
    IngestionItemStatus, IngestionMode, IngestionRunStatus, SourceKind,
)


class Provenance(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    branch: str | None = Field(default=None, max_length=255)
    commit_sha: str | None = Field(default=None, min_length=7, max_length=64)
    service: str | None = Field(default=None, max_length=255)
    environment: str | None = Field(default=None, max_length=255)
    source_created_at: AwareDatetime | None = None
    source_modified_at: AwareDatetime | None = None


class RecordBase(Provenance):
    locator: str = Field(min_length=1, max_length=2048)

    @field_validator("locator")
    @classmethod
    def normalize_locator(cls, value: str) -> str:
        value = value.strip().replace("\\", "/")
        if not value or value.startswith("/") or any(p in {"", ".", ".."} for p in value.split("/")) or any(ord(c) < 32 or c == ":" for c in value):
            raise ValueError("Locator must be a safe relative identifier or path.")
        return value


class LogEntry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    timestamp: AwareDatetime | None = None
    level: str | None = Field(default=None, max_length=30)
    message: str = Field(min_length=1)


class LogRecord(RecordBase):
    source_kind: Literal[SourceKind.LOG]
    entries: list[LogEntry] = Field(min_length=1)


class StackFrame(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    function: str = Field(min_length=1)
    file: str | None = None
    line: int | None = Field(default=None, ge=1)


class StackTraceRecord(RecordBase):
    source_kind: Literal[SourceKind.STACK_TRACE]
    exception_type: str = Field(min_length=1)
    exception_message: str = Field(min_length=1)
    frames: list[StackFrame] = Field(min_length=1)


class IncidentRecord(RecordBase):
    source_kind: Literal[SourceKind.INCIDENT]
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    occurred_at: AwareDatetime
    severity: str | None = Field(default=None, max_length=50)


class CommitRecord(RecordBase):
    source_kind: Literal[SourceKind.COMMIT]
    sha: str = Field(min_length=7, max_length=64)
    author: str = Field(min_length=1)
    message: str = Field(min_length=1)
    committed_at: AwareDatetime


class PullRequestRecord(RecordBase):
    source_kind: Literal[SourceKind.PULL_REQUEST]
    number: int = Field(ge=1)
    title: str = Field(min_length=1)
    state: Literal["open", "closed", "merged"]
    author: str = Field(min_length=1)
    url: HttpUrl | None = None


class DeploymentRecord(RecordBase):
    source_kind: Literal[SourceKind.DEPLOYMENT]
    deployment_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    deployed_at: AwareDatetime
    status: Literal["pending", "running", "succeeded", "failed", "rolled_back"]


StructuredRecord = Annotated[
    LogRecord | StackTraceRecord | IncidentRecord | CommitRecord | PullRequestRecord | DeploymentRecord,
    Field(discriminator="source_kind"),
]


class RecordIngestionRequest(BaseModel):
    workspace_id: UUID
    repository_id: UUID | None = None
    item: StructuredRecord


class BatchRecordIngestionRequest(BaseModel):
    workspace_id: UUID
    repository_id: UUID | None = None
    items: list[StructuredRecord] = Field(min_length=1, max_length=1000)


class FileCandidate(Provenance):
    locator: str = Field(min_length=1, max_length=2048)
    source_kind: SourceKind | None = None

    @field_validator("locator")
    @classmethod
    def validate_locator(cls, value: str) -> str:
        return RecordBase.normalize_locator(value)


class BatchFileManifest(BaseModel):
    workspace_id: UUID
    repository_id: UUID | None = None
    items: list[FileCandidate] = Field(min_length=1, max_length=1000)


class IngestionItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    outcome: str | None
    candidate_locator: str
    source_id: UUID | None
    source_version_id: UUID | None
    status: IngestionItemStatus
    attempt_count: int
    processing_started_at: AwareDatetime | None
    error_code: str | None
    failure_reason: str | None
    completed_at: AwareDatetime | None


class IngestionRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workspace_id: UUID
    repository_id: UUID | None
    mode: IngestionMode
    status: IngestionRunStatus
    started_at: AwareDatetime
    completed_at: AwareDatetime | None
    summary: dict
    failure_reason: str | None
    total_items: int
    succeeded_items: int
    duplicate_items: int
    failed_items: int
    items: list[IngestionItemRead]
