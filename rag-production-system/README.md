# Production Knowledge System

This repository contains the current implementation through Slice 3.

## Slice 1: domain identity and persistence

- Workspaces and repositories
- Versioned sources with provenance and ingestion lifecycle state
- SQLAlchemy models and session infrastructure
- FastAPI endpoints for creating workspaces and repositories
- Alembic migration for the domain schema

## Slice 2: source content intake

- Streaming validation and SHA-256 hashing of source content
- Immutable source versions
- Content-addressed blob metadata and deduplication
- Injected blob-storage interface with a local filesystem implementation
- Atomic cleanup when storage or persistence fails
- Alembic migration for content blobs

## Slice 3: direct and batch engineering source intake

- Single and partial-success batch endpoints for files and typed JSON records
- Conservative repository-file classification with explicit kind overrides
- Traceable ingestion runs/items, source lookup/creation, and typed provenance metadata

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The default database is SQLite at `data/domain.db`. Set `DATABASE_URL` to use a different SQLAlchemy-compatible database.

## Database

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

## Run

```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

Current API endpoints:

- `POST /workspaces`
- `POST /repositories`
- `POST /ingestions/files` and `POST /ingestions/files/batch`
- `POST /ingestions/records` and `POST /ingestions/records/batch`
- Interactive API documentation at `/docs`

## Testing

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s app\tests -v
```
