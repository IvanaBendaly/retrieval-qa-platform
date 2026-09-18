import enum
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON, CheckConstraint, DateTime, Enum, ForeignKey, ForeignKeyConstraint,
    Index, Integer, String, UniqueConstraint, Uuid, event, inspect, text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(DateTime(timezone=True))

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is None:
            raise ValueError("Datetime values must include a timezone.")
        return value.astimezone(timezone.utc) if value is not None else None

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc) if value is not None else None


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class Base(DeclarativeBase):
    pass


class RepositoryProvider(str, enum.Enum):
    GITHUB = "github"
    GITLAB = "gitlab"
    BITBUCKET = "bitbucket"
    OTHER = "other"


class SourceKind(str, enum.Enum):
    CODE = "code"
    TEST = "test"
    DOCUMENTATION = "documentation"
    LOG = "log"
    STACK_TRACE = "stack_trace"
    INCIDENT = "incident"
    RUNBOOK = "runbook"
    COMMIT = "commit"
    PULL_REQUEST = "pull_request"
    DEPLOYMENT = "deployment"


class IngestionState(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class IngestionMode(str, enum.Enum):
    SINGLE = "single"
    BATCH = "batch"


class IngestionRunStatus(str, enum.Enum):
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class IngestionItemStatus(str, enum.Enum):
    PROCESSING = "processing"
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    DUPLICATE = "duplicate"
    FAILED = "failed"


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False)


class Workspace(TimestampMixin, Base):
    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(255), nullable=True)
    repositories: Mapped[list["Repository"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")
    sources: Mapped[list["Source"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")
    ingestion_runs: Mapped[list["IngestionRun"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )


class Repository(TimestampMixin, Base):
    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint("provider", "external_repository_id", name="uq_repository_provider_external_id"),
        UniqueConstraint("workspace_id", "canonical_url", name="uq_repository_workspace_url"),
        UniqueConstraint("id", "workspace_id", name="uq_repository_id_workspace"),
        Index("ix_repositories_workspace_id", "workspace_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[RepositoryProvider] = mapped_column(Enum(RepositoryProvider, native_enum=False), nullable=False)
    canonical_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    owner: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    external_repository_id: Mapped[str] = mapped_column(String(255), nullable=False)
    last_synced_commit_sha: Mapped[str | None] = mapped_column(String(64))
    import_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    workspace: Mapped[Workspace] = relationship(back_populates="repositories")
    sources: Mapped[list["Source"]] = relationship(back_populates="repository", viewonly=True)
    ingestion_runs: Mapped[list["IngestionRun"]] = relationship(back_populates="repository", viewonly=True)


class Source(TimestampMixin, Base):
    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("workspace_id", "repository_id", "source_kind", "locator", name="uq_source_scoped_locator"),
        ForeignKeyConstraint(
            ["current_version_id", "id"], ["source_versions.id", "source_versions.source_id"],
            name="fk_source_current_own_version", use_alter=True,
        ),
        ForeignKeyConstraint(
            ["repository_id", "workspace_id"], ["repositories.id", "repositories.workspace_id"],
            name="fk_source_repository_workspace", ondelete="CASCADE",
        ),
        Index("ix_sources_workspace_id", "workspace_id"),
        Index("ix_sources_repository_id", "repository_id"),
        Index("ix_sources_kind", "source_kind"),
        Index(
            "uq_source_repository_locator", "repository_id", "source_kind", "locator", unique=True,
            sqlite_where=text("repository_id IS NOT NULL"), postgresql_where=text("repository_id IS NOT NULL"),
        ),
        Index(
            "uq_source_workspace_locator", "workspace_id", "source_kind", "locator", unique=True,
            sqlite_where=text("repository_id IS NULL"), postgresql_where=text("repository_id IS NULL"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    repository_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    source_kind: Mapped[SourceKind] = mapped_column(Enum(SourceKind, native_enum=False), nullable=False)
    locator: Mapped[str] = mapped_column(String(2048), nullable=False)
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    generation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    workspace: Mapped[Workspace] = relationship(back_populates="sources", foreign_keys=[workspace_id])
    repository: Mapped[Repository | None] = relationship(back_populates="sources", viewonly=True)
    versions: Mapped[list["SourceVersion"]] = relationship(
        back_populates="source", cascade="all, delete-orphan", foreign_keys="SourceVersion.source_id"
    )
    current_version: Mapped["SourceVersion | None"] = relationship(
        foreign_keys=[current_version_id], post_update=True
    )


class ContentBlob(Base):
    __tablename__ = "content_blobs"
    __table_args__ = (
        CheckConstraint("length(content_hash) = 64", name="ck_content_blob_sha256_length"),
        CheckConstraint("size_bytes > 0", name="ck_content_blob_positive_size"),
    )
    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    source_versions: Mapped[list["SourceVersion"]] = relationship(back_populates="content_blob")


class SourceVersion(Base):
    __tablename__ = "source_versions"
    __table_args__ = (
        UniqueConstraint("source_id", "version_number", name="uq_source_version_number"),
        UniqueConstraint("id", "source_id", name="uq_source_version_id_source"),
        CheckConstraint("version_number >= 1", name="ck_source_version_positive"),
        Index("ix_source_versions_source_id", "source_id"),
        Index("ix_source_versions_content_hash", "content_hash"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    blob_reference: Mapped[str | None] = mapped_column(String(2048))
    content_blob_hash: Mapped[str | None] = mapped_column(
        ForeignKey("content_blobs.content_hash", ondelete="RESTRICT")
    )
    original_name: Mapped[str] = mapped_column(String(1024), nullable=False)
    original_path: Mapped[str] = mapped_column(String(2048), nullable=False)
    branch: Mapped[str | None] = mapped_column(String(255))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    service: Mapped[str | None] = mapped_column(String(255))
    environment: Mapped[str | None] = mapped_column(String(255))
    source_created_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    source_modified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    extra_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict, nullable=False)
    ingestion_state: Mapped[IngestionState] = mapped_column(
        Enum(IngestionState, native_enum=False), default=IngestionState.PENDING, nullable=False
    )
    failure_code: Mapped[str | None] = mapped_column(String(100))
    failure_reason: Mapped[str | None] = mapped_column(String(2000))
    source: Mapped[Source] = relationship(back_populates="versions", foreign_keys=[source_id])
    content_blob: Mapped[ContentBlob | None] = relationship(back_populates="source_versions")
    ingestion_items: Mapped[list["IngestionItem"]] = relationship(back_populates="source_version")


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["repository_id", "workspace_id"], ["repositories.id", "repositories.workspace_id"],
            name="fk_ingestion_run_repository_workspace", ondelete="CASCADE",
        ),
        CheckConstraint("total_items >= 0", name="ck_ingestion_run_total_nonnegative"),
        CheckConstraint("succeeded_items >= 0", name="ck_ingestion_run_succeeded_nonnegative"),
        CheckConstraint("duplicate_items >= 0", name="ck_ingestion_run_duplicate_nonnegative"),
        CheckConstraint("failed_items >= 0", name="ck_ingestion_run_failed_nonnegative"),
        Index("ix_ingestion_runs_workspace_id", "workspace_id"),
        Index("ix_ingestion_runs_repository_id", "repository_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    repository_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    mode: Mapped[IngestionMode] = mapped_column(Enum(IngestionMode, native_enum=False), nullable=False)
    status: Mapped[IngestionRunStatus] = mapped_column(
        Enum(IngestionRunStatus, native_enum=False), default=IngestionRunStatus.PROCESSING, nullable=False
    )
    summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String(2000))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    total_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    workspace: Mapped[Workspace] = relationship(back_populates="ingestion_runs", foreign_keys=[workspace_id])
    repository: Mapped[Repository | None] = relationship(back_populates="ingestion_runs", viewonly=True)
    items: Mapped[list["IngestionItem"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="IngestionItem.created_at"
    )


class IngestionItem(Base):
    __tablename__ = "ingestion_items"
    __table_args__ = (
        CheckConstraint("attempt_count >= 1", name="ck_ingestion_item_attempt_positive"),
        Index("ix_ingestion_items_run_id", "run_id"),
        Index("ix_ingestion_items_source_version_id", "source_version_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="CASCADE"), nullable=False)
    outcome: Mapped[str | None] = mapped_column(String(20))
    candidate_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    candidate_locator: Mapped[str] = mapped_column(String(2048), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    source_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source_versions.id", ondelete="SET NULL")
    )
    status: Mapped[IngestionItemStatus] = mapped_column(
        Enum(IngestionItemStatus, native_enum=False), default=IngestionItemStatus.PENDING, nullable=False
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    processing_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    error_code: Mapped[str | None] = mapped_column(String(100))
    failure_reason: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    run: Mapped[IngestionRun] = relationship(back_populates="items")
    source: Mapped[Source | None] = relationship()
    source_version: Mapped[SourceVersion | None] = relationship(back_populates="ingestion_items")


@event.listens_for(SourceVersion, "before_update")
def _prevent_source_version_update(mapper, connection, target) -> None:
    state = inspect(target)
    lifecycle_fields = {"ingestion_state", "failure_code", "failure_reason"}
    changed = {
        attribute.key for attribute in state.mapper.column_attrs
        if state.attrs[attribute.key].history.has_changes()
    }
    if changed - lifecycle_fields:
        raise ValueError("SourceVersion evidence and provenance are immutable; create a new version instead.")


@event.listens_for(Session, "before_flush")
def _validate_current_versions(session, flush_context, instances) -> None:
    for source in (item for item in session.dirty if isinstance(item, Source)):
        if source.current_version_id is None:
            continue
        version = session.get(SourceVersion, source.current_version_id)
        if version is None or version.source_id != source.id:
            raise ValueError("A source's current version must belong to that same source.")


class SourceEvent(Base):
    """Transactional outbox for downstream invalidation and processing."""
    __tablename__ = "source_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id"), nullable=False)
    version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
