# Engineering Evidence Ingestion

FastAPI, SQLAlchemy and local content-addressed storage implement CORE 1 of the AI Production Debugging / Code Intelligence System. All ten evidence kinds enter through file or typed record ingestion. No parser, embeddings or search index is implemented here.

## Run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

The default database is `data/domain.db`; configure `DATABASE_URL` and `BLOB_STORAGE_ROOT` as needed. `/docs` is the interactive ingestion demo, including request schemas, multipart uploads, record examples and response schemas.

## API

- `POST /workspaces`, `GET /workspaces`, `GET /workspaces/{id}`
- `POST /repositories`, `GET /repositories?workspace_id=...`
- `POST /repositories/{id}/import`: import the registered public GitHub repository's configured branch.
- `POST /ingestions/files`, `POST /ingestions/files/batch`: multipart file intake; batches pair files with manifest items in order.
- `POST /ingestions/records`, `POST /ingestions/records/batch`: typed logs, traces, incidents, commits, PRs and deployments.
- `GET /ingestions?workspace_id=...`, `GET /ingestions/{id}`: item results, attempts, failures and added/changed/unchanged/failed summaries.
- `POST /ingestions/{run}/items/{item}/retry/file`: resubmit bytes for one failed file, keeping its locator and provenance.
- `POST /ingestions/{run}/items/{item}/retry/record`: retry the persisted validated record.
- `POST /ingestions/{run}/items/{item}/retry/github`: retrieve the failed item's pinned Git blob again.
- `POST /ingestions/{run}/recover`: explicitly mark interrupted items failed in processing runs with no item started in the last hour, then retry individual items.
- `GET /sources?workspace_id=...`, `GET /sources/{id}`: logical identity, current version, processing status and generation.
- `GET /sources/{id}/versions`, `GET /sources/{id}/raw?version_id=...`: immutable history and raw evidence; omit version ID for current content.
- `POST /sources/{id}/refresh`: invalidate prior processing and requeue the current version without manufacturing a content change.
- `DELETE /sources/{id}`: idempotent soft deletion with downstream invalidation; historical blobs remain for audit and other sources that share them.
- `GET /sources/events?after=0&limit=100`: durable, cursor-based invalidation and processing events.

## Lifecycle and limits

Reuploading current bytes reuses the version. Changed bytes create a new version, including reverting to an older content hash. Different logical sources share physical SHA-256 blobs. Reimporting a deleted locator restores its logical identity with a new version. Structured record hashes exclude intake locator/provenance fields; those remain on the source version and ingestion item.

Each accepted version starts `pending`. The future processor uses `set_processing_state` with source ID, version ID and generation to claim `processing` and finish `ready` or `failed`. A newer version, refresh or deletion invalidates old worker results. Consumers persist their own event cursor and apply invalidation idempotently; they must enforce generation checks when publishing derived data. Events and source mutations commit together.

Uploads require UTF-8, safe relative locators and supported extensions. Files are limited to 20 MiB, batches to 1000 items and HTTP request bodies to 100 MiB. Invalid request schemas return 422; per-item content/storage failures are persisted in the run, allowing partial batch success. Database outages return 503 when even failure status cannot be persisted.

GitHub imports are unauthenticated, public-only and pinned to a commit. They compare Git blob hashes to avoid downloading unchanged files. Unsupported files, symlinks and submodules are excluded. Limits: 10000 tree entries, 1000 supported files, 100 MiB declared content, ten minutes per import, 30 seconds per provider request and 30 MiB per provider response. Truncated trees fail without deletion. Only a successful complete snapshot reconciles removals, and only sources previously managed by GitHub import are removed. Import locks expire after fifteen minutes following a crash. After retrying a partial import, rerun import to reconcile deletions and advance the repository checkpoint.

No external authentication is configured; run this portfolio service locally. GitLab, Bitbucket, live streams and enterprise authentication are outside this feature.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s app\tests -v
```

Tests exercise every evidence category, mixed batches, idempotency, shared blobs, reversion history, raw retrieval, isolated retries, malformed/unsafe/empty/oversized inputs, storage/database failures, migrations, stale workers, deletion/restore and deterministic GitHub import/provider failures. Tests use a temporary database and blob directory; GitHub fixtures require no network credentials.
