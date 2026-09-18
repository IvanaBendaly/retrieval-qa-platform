"""Bounded, unauthenticated public GitHub snapshot imports."""
import base64
import hashlib
import json
import re
from datetime import timedelta
from io import BytesIO
from pathlib import PurePosixPath
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from sqlalchemy import select, update, or_

from app.db.models import IngestionItem, IngestionItemStatus, IngestionMode, IngestionRunStatus, Repository, Source, utc_now
from app.schemas.ingestion import FileCandidate
from app.services.ingestion_service import (
    SourceClassificationError, _create_run, _complete_item, _finish_run,
    classify_repository_file, ingest_files,
)
from app.services.source_lifecycle import LifecycleConflict, change_source


class GitHubError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHubClient:
    def get(self, path: str) -> dict:
        request = Request("https://api.github.com" + path, headers={
            "Accept": "application/vnd.github+json", "User-Agent": "engineering-evidence-importer",
        })
        try:
            with build_opener(NoRedirect()).open(request, timeout=30) as response:
                data = response.read(30 * 1024 * 1024 + 1)
            if len(data) > 30 * 1024 * 1024:
                raise GitHubError("GitHub response exceeds the 30 MiB limit.")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError()
            return result
        except HTTPError as error:
            raise GitHubError(f"GitHub returned HTTP {error.code}; check repository visibility or rate limits.") from error
        except (URLError, TimeoutError, OSError, ValueError) as error:
            raise GitHubError("GitHub request failed or returned malformed data; retry the import.") from error

    def snapshot(self, repository):
        if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", value) for value in (repository.owner, repository.name)):
            raise GitHubError("Invalid GitHub owner or repository name.")
        prefix = f"/repos/{repository.owner}/{repository.name}"
        info = self.get(prefix)
        if info.get("private") is not False:
            raise GitHubError("Only public repositories are supported.")
        commit = self.get(prefix + "/commits/" + quote(repository.default_branch, safe=""))
        sha = commit.get("sha", "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise GitHubError("GitHub returned an invalid commit SHA.")
        tree = self.get(prefix + f"/git/trees/{sha}?recursive=1")
        if tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
            raise GitHubError("Repository tree is incomplete; no sources were removed.")
        if len(tree["tree"]) > 10000:
            raise GitHubError("Repository exceeds the 10000-entry limit.")
        return sha, tree["tree"]

    def blob(self, repository, sha: str) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise GitHubError("Invalid GitHub blob SHA.")
        result = self.get(f"/repos/{repository.owner}/{repository.name}/git/blobs/{sha}")
        try:
            if result["encoding"] != "base64":
                raise ValueError()
            content = base64.b64decode("".join(result["content"].split()), validate=True)
            digest = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
            if digest != sha:
                raise ValueError()
            return content
        except (KeyError, ValueError, TypeError) as error:
            raise GitHubError("GitHub blob failed content integrity validation.") from error


def get_github_client():
    return GitHubClient()


def import_repository(session, storage, repository, client):
    started = utc_now()
    claimed = session.execute(update(Repository).where(
        Repository.id == repository.id,
        or_(Repository.import_started_at.is_(None), Repository.import_started_at < started - timedelta(minutes=15)),
    ).values(import_started_at=started))
    if claimed.rowcount != 1:
        session.rollback()
        raise LifecycleConflict("A repository import is already running; retry after it finishes.")
    session.commit()
    try:
        return _import_repository(session, storage, repository, client)
    finally:
        session.rollback()
        session.execute(update(Repository).where(
            Repository.id == repository.id, Repository.import_started_at == started,
        ).values(import_started_at=None))
        session.commit()


def _import_repository(session, storage, repository, client):
    run = _create_run(session, repository.workspace_id, repository.id, IngestionMode.BATCH, [])
    deadline = monotonic() + 600
    try:
        sha, entries = client.snapshot(repository)
        candidates = []
        for entry in entries:
            if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                continue
            try:
                if monotonic() > deadline:
                    raise GitHubError("Import exceeded ten minutes; retry remaining failed items.")
                kind = classify_repository_file(entry["path"])
            except SourceClassificationError:
                continue
            candidate = FileCandidate(locator=entry["path"], source_kind=kind,
                                      branch=repository.default_branch, commit_sha=sha)
            candidates.append((candidate, entry))
        if len(candidates) > 1000 or sum(e.get("size", 0) for _, e in candidates) > 100 * 1024 * 1024:
            raise GitHubError("Import exceeds 1000 supported files or 100 MiB.")
        run.items = [IngestionItem(candidate_locator=c.locator, candidate_data={
            **c.model_dump(mode="json", exclude_none=True), "github_blob_sha": e["sha"],
        }) for c, e in candidates]
        run.total_items = len(run.items)
        session.commit()
        for item, (candidate, entry) in zip(run.items, candidates, strict=True):
            try:
                if monotonic() > deadline:
                    raise GitHubError("Import exceeded ten minutes; retry remaining failed items.")
                item.status = IngestionItemStatus.PROCESSING
                item.processing_started_at = utc_now()
                session.commit()
                if entry.get("size", 0) > 20 * 1024 * 1024:
                    raise GitHubError("File exceeds the 20 MiB limit.")
                source = session.scalar(select(Source).where(
                    Source.repository_id == repository.id, Source.locator == candidate.locator,
                    Source.source_kind == candidate.source_kind, Source.deleted_at.is_(None)))
                previous = source.current_version if source else None
                if previous:
                    with storage.open(previous.content_blob.storage_key) as reader:
                        content = reader.read()
                    git_hash = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
                    if git_hash == entry["sha"]:
                        _complete_item(session, item.id, status=IngestionItemStatus.DUPLICATE,
                                       source_id=source.id, source_version_id=previous.id, outcome="unchanged")
                        continue
                content = client.blob(repository, entry["sha"])
                ingest_files(session, storage, repository.workspace_id, repository.id,
                             [(candidate, PurePosixPath(candidate.locator).name, BytesIO(content))], retry_item=item,
                             extra_metadata={"origin": "github", "repository_url": repository.canonical_url,
                                             "git_blob_sha": entry["sha"]})
                item.candidate_data = {**item.candidate_data, "github_blob_sha": entry["sha"]}
                session.commit()
            except Exception as error:
                session.rollback()
                _complete_item(session, item.id, status=IngestionItemStatus.FAILED, error=error)
        run = _finish_run(session, run.id)
        # Reconcile deletions only after a complete, successful snapshot.
        if not run.failed_items:
            paths = {c.locator for c, _ in candidates}
            sources = list(session.scalars(select(Source).where(Source.repository_id == repository.id,
                                                                 Source.deleted_at.is_(None))))
            removed = 0
            for source in sources:
                if (source.locator not in paths and source.current_version
                        and source.current_version.extra_metadata.get("origin") == "github"):
                    change_source(session, source, "deleted")
                    removed += 1
            repository.last_synced_commit_sha = sha
            run.summary = {**run.summary, "deleted": removed, "commit_sha": sha}
            session.commit()
        return run
    except Exception as error:
        session.rollback()
        run.status = IngestionRunStatus.FAILED
        run.failure_reason = str(error)[:2000]
        run.completed_at = utc_now()
        session.commit()
        return run
