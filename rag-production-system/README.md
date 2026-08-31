# Production Knowledge System

This repository contains the current implementation through Slice 2.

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
- Interactive API documentation at `/docs`

## Testing

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s app\tests -v
```
