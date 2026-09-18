from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.models import IngestionState, Source, SourceEvent, SourceVersion, utc_now


class LifecycleConflict(Exception):
    pass


def change_source(session: Session, source: Source, action: str) -> None:
    generation = source.generation
    values = {"generation": generation + 1}
    if action == "deleted":
        values["deleted_at"] = utc_now()
    result = session.execute(update(Source).where(
        Source.id == source.id, Source.generation == generation, Source.deleted_at.is_(None),
    ).values(**values), execution_options={"synchronize_session": False})
    if result.rowcount != 1:
        session.rollback()
        raise LifecycleConflict("Source changed concurrently; reload and retry.")
    if action == "refresh" and source.current_version_id:
        version = session.get(SourceVersion, source.current_version_id)
        version.ingestion_state = IngestionState.PENDING
        version.failure_code = None
        version.failure_reason = None
    session.add(SourceEvent(source_id=source.id, version_id=source.current_version_id,
                            generation=generation + 1, action=action))
    session.commit()
    session.expire(source)


def set_processing_state(session: Session, source_id: UUID, version_id: UUID,
                         generation: int, state: IngestionState,
                         failure_reason: str | None = None) -> None:
    """Workers must supply the generation they claimed, including after a refresh."""
    source = session.scalar(select(Source).where(Source.id == source_id).execution_options(populate_existing=True))
    if (source is None or source.deleted_at is not None or source.current_version_id != version_id
            or source.generation != generation):
        raise LifecycleConflict("Processing result is stale.")
    claimed = session.execute(update(Source).where(
        Source.id == source_id, Source.current_version_id == version_id,
        Source.generation == generation, Source.deleted_at.is_(None),
    ).values(generation=generation))
    if claimed.rowcount != 1:
        session.rollback()
        raise LifecycleConflict("Processing result is stale.")
    version = session.get(SourceVersion, version_id, populate_existing=True)
    allowed = {IngestionState.PENDING: {IngestionState.PROCESSING},
               IngestionState.PROCESSING: {IngestionState.READY, IngestionState.FAILED}}
    if state not in allowed.get(version.ingestion_state, set()):
        raise LifecycleConflict("Invalid processing transition.")
    if state == IngestionState.FAILED and not failure_reason:
        raise LifecycleConflict("Failed processing requires a reason.")
    version.ingestion_state = state
    version.failure_reason = failure_reason
    version.failure_code = "PROCESSING_FAILED" if failure_reason else None
    session.commit()
