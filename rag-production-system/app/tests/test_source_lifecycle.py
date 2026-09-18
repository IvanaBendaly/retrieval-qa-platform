import hashlib
import unittest
from unittest.mock import patch
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ContentBlob, IngestionState, Source, SourceVersion
from app.main import app
from app.services.github_import import GitHubError, get_github_client
from app.services.source_lifecycle import LifecycleConflict, set_processing_state
from app.storage.base import StorageError
from app.tests import test_ingestion as fixtures


class FakeGitHub:
    def __init__(self):
        self.files = {"src/main.py": b"print(1)", "docs/guide.md": b"# Guide"}
        self.downloads = []
        self.fail_path = None
        self.fail_snapshot = False

    def snapshot(self, repository):
        if self.fail_snapshot:
            raise GitHubError("Repository tree is incomplete; no sources were removed.")
        return "a" * 40, [{"path": path, "type": "blob", "mode": "100644", "size": len(content),
                           "sha": self.sha(content)} for path, content in self.files.items()]

    @staticmethod
    def sha(content):
        return hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()

    def blob(self, repository, sha):
        self.downloads.append(sha)
        for path, content in self.files.items():
            if self.sha(content) == sha:
                if path == self.fail_path:
                    raise GitHubError("GitHub rate limit; retry later.")
                return content
        raise GitHubError("Blob not found.")


class SourceLifecycleTests(unittest.TestCase):
    setUp = fixtures.IngestionApiTests.setUp
    tearDown = fixtures.IngestionApiTests.tearDown
    _file_batch = fixtures.IngestionApiTests._file_batch

    def upload(self, content=b"print(1)", locator="main.py"):
        response = self._file_batch([({"locator": locator}, locator.split("/")[-1], content)])
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_version_reversion_raw_history_and_shared_blob(self):
        first = self.upload()
        source_id = first["items"][0]["source_id"]
        self.assertEqual(self.upload()["summary"]["unchanged"], 1)
        self.assertEqual(self.upload(b"print(2)")["summary"]["changed"], 1)
        self.assertEqual(self.upload()["summary"]["changed"], 1)
        history = self.client.get(f"/sources/{source_id}/versions").json()
        self.assertEqual([v["version_number"] for v in history], [1, 2, 3])
        self.assertEqual(self.client.get(f"/sources/{source_id}/raw").content, b"print(1)")
        self.assertEqual(self.client.get(f"/sources/{source_id}/raw", params={"version_id": history[1]["id"]}).content, b"print(2)")
        self.upload(locator="other.py")
        with Session(self.engine) as session:
            self.assertEqual(len(list(session.scalars(select(ContentBlob)))), 2)
        detail = self.client.get(f"/sources/{source_id}").json()
        self.assertEqual(detail["processing_status"], "pending")
        self.assertEqual(detail["generation"], 3)
        self.assertEqual(len(self.client.get("/sources", params={"workspace_id": self.workspace_id}).json()), 2)

    def test_refresh_delete_restore_and_stale_worker(self):
        item = self.upload()["items"][0]
        source_id, version_id = UUID(item["source_id"]), UUID(item["source_version_id"])
        with Session(self.engine) as session:
            set_processing_state(session, source_id, version_id, 1, IngestionState.PROCESSING)
        refreshed = self.client.post(f"/sources/{source_id}/refresh")
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json()["generation"], 2)
        with Session(self.engine) as session:
            with self.assertRaises(LifecycleConflict):
                set_processing_state(session, source_id, version_id, 1, IngestionState.READY)
            set_processing_state(session, source_id, version_id, 2, IngestionState.PROCESSING)
            set_processing_state(session, source_id, version_id, 2, IngestionState.FAILED, "Parser rejected syntax")
        self.assertEqual(self.client.get(f"/sources/{source_id}").json()["failure_reason"], "Parser rejected syntax")
        self.assertEqual(self.client.delete(f"/sources/{source_id}").status_code, 204)
        self.assertEqual(self.client.delete(f"/sources/{source_id}").status_code, 204)
        self.assertEqual(self.client.get(f"/sources/{source_id}/raw").status_code, 404)
        events = self.client.get("/sources/events").json()
        self.assertEqual([e["action"] for e in events], ["updated", "refresh", "deleted"])
        restored = self.upload()["items"][0]
        self.assertEqual(restored["source_id"], str(source_id))
        self.assertNotEqual(restored["source_version_id"], str(version_id))

    def test_retry_one_failed_file_preserves_batch_and_attempts(self):
        run = self._file_batch([
            ({"locator": "good.py"}, "good.py", b"pass"),
            ({"locator": "bad.py"}, "bad.py", b""),
        ]).json()
        good, bad = run["items"]
        url = f'/ingestions/{run["id"]}/items/{bad["id"]}/retry/file'
        retry = self.client.post(url, files={"file": ("bad.py", b"pass")})
        self.assertEqual(retry.status_code, 200, retry.text)
        result = retry.json()
        self.assertEqual(result["id"], run["id"])
        self.assertEqual(result["status"], "completed")
        by_id = {i["id"]: i for i in result["items"]}
        self.assertEqual(by_id[good["id"]], good)
        self.assertEqual(by_id[bad["id"]]["attempt_count"], 2)
        self.assertIsNone(by_id[bad["id"]]["failure_reason"])
        self.assertEqual(self.client.post(url, files={"file": ("bad.py", b"pass")}).status_code, 409)
        self.assertEqual(self.client.get(f'/ingestions/{run["id"]}').status_code, 200)

    def test_invalid_paths_dates_and_blank_bytes(self):
        for locator in ("../main.py", "C:/main.py", "a/./main.py", "a//main.py", "a\x00.py"):
            response = self._file_batch([({"locator": locator}, "main.py", b"pass")])
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.upload(b" \n\t")["items"][0]["error_code"], "EMPTY_CONTENT")
        self.assertEqual(self.upload(b"\xff")["items"][0]["error_code"], "CORRUPTED_CONTENT")
        response = self._file_batch([({"locator": "main.py", "source_created_at": "2026-01-01T00:00:00"}, "main.py", b"pass")])
        self.assertEqual(response.status_code, 422, response.text)
        with Session(self.engine) as session:
            self.assertEqual(list(session.scalars(select(Source))), [])

    def test_github_incremental_import_summary_and_removal(self):
        github = FakeGitHub()
        app.dependency_overrides[get_github_client] = lambda: github
        url = f"/repositories/{self.repository_id}/import"
        first = self.client.post(url)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["summary"]["added"], 2)
        self.assertEqual(len(github.downloads), 2)
        repeated = self.client.post(url).json()
        self.assertEqual(repeated["summary"]["unchanged"], 2)
        self.assertEqual(len(github.downloads), 2)
        github.files["src/main.py"] = b"print(2)"
        del github.files["docs/guide.md"]
        changed = self.client.post(url).json()
        self.assertEqual(changed["summary"]["changed"], 1)
        self.assertEqual(changed["summary"]["deleted"], 1)
        self.assertEqual(len(github.downloads), 3)
        sources = self.client.get("/sources", params={"workspace_id": self.workspace_id}).json()
        self.assertEqual(len(sources), 1)
        versions = self.client.get(f'/sources/{sources[0]["id"]}/versions').json()
        self.assertEqual(versions[-1]["commit_sha"], "a" * 40)
        self.assertEqual(versions[-1]["extra_metadata"]["origin"], "github")

    def test_github_partial_failure_retry_and_incomplete_snapshot(self):
        github = FakeGitHub()
        github.fail_path = "src/main.py"
        app.dependency_overrides[get_github_client] = lambda: github
        url = f"/repositories/{self.repository_id}/import"
        run = self.client.post(url).json()
        self.assertEqual(run["status"], "partial")
        failed = next(i for i in run["items"] if i["status"] == "failed")
        self.assertEqual(failed["error_code"], "GITHUB_ERROR")
        github.fail_path = None
        retry = self.client.post(f'/ingestions/{run["id"]}/items/{failed["id"]}/retry/github')
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["status"], "completed")
        github.fail_snapshot = True
        failed_run = self.client.post(url).json()
        self.assertEqual(failed_run["status"], "failed")
        self.assertIn("incomplete", failed_run["failure_reason"])
        self.assertEqual(len(self.client.get("/sources", params={"workspace_id": self.workspace_id}).json()), 2)

    def test_record_retry_storage_failure_and_persisted_provenance(self):
        record = {"source_kind": "deployment", "locator": "deploy/123", "deployment_id": "123",
                  "version": "v1", "deployed_at": "2026-09-17T10:00:00Z", "status": "succeeded"}
        with patch.object(self.storage, "put", side_effect=StorageError("Disk unavailable")):
            run = self.client.post("/ingestions/records", json={"workspace_id": self.workspace_id, "item": record}).json()
        item = run["items"][0]
        self.assertEqual(item["status"], "failed")
        self.assertEqual(item["error_code"], "BLOB_STORAGE_UNAVAILABLE")
        with Session(self.engine) as session:
            self.assertEqual(list(session.scalars(select(Source))), [])
        response = self.client.post(f'/ingestions/{run["id"]}/items/{item["id"]}/retry/record')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["items"][0]["attempt_count"], 2)
        self.assertEqual(response.json()["status"], "completed")

    def test_changed_source_and_deleted_source_reject_old_processing(self):
        item = self.upload()["items"][0]
        source_id, version_id = UUID(item["source_id"]), UUID(item["source_version_id"])
        with Session(self.engine) as session:
            set_processing_state(session, source_id, version_id, 1, IngestionState.PROCESSING)
        changed = self.upload(b"print(2)")["items"][0]
        with Session(self.engine) as session:
            with self.assertRaises(LifecycleConflict):
                set_processing_state(session, source_id, version_id, 1, IngestionState.READY)
        self.client.delete(f"/sources/{source_id}")
        with Session(self.engine) as session:
            with self.assertRaises(LifecycleConflict):
                set_processing_state(session, source_id, UUID(changed["source_version_id"]), 2, IngestionState.PROCESSING)

    def test_interrupted_run_recovery_is_explicit_and_retryable(self):
        from app.db.models import IngestionRun, IngestionItemStatus, IngestionRunStatus, utc_now
        run = self.upload()
        with Session(self.engine) as session:
            stored = session.get(IngestionRun, UUID(run["id"]))
            stored.status = IngestionRunStatus.PROCESSING
            stored.started_at = utc_now() - timedelta(hours=2)
            stored.items[0].status = IngestionItemStatus.PROCESSING
            stored.items[0].processing_started_at = utc_now() - timedelta(hours=2)
            session.commit()
        recovered = self.client.post(f'/ingestions/{run["id"]}/recover')
        self.assertEqual(recovered.status_code, 200, recovered.text)
        self.assertEqual(recovered.json()["items"][0]["error_code"], "INTERRUPTED")
        self.assertEqual(recovered.json()["status"], "failed")

    def test_request_size_limit_and_malformed_json_file(self):
        response = self.client.post("/ingestions/records", content=b"{}",
                                    headers={"content-length": str(101 * 1024 * 1024)})
        self.assertEqual(response.status_code, 413)
        response = self._file_batch([({"locator": "events.json", "source_kind": "log"}, "events.json", b"{")])
        self.assertEqual(response.json()["items"][0]["error_code"], "CORRUPTED_CONTENT")

    def test_repository_import_lock_rejects_overlap_and_recovers_expired_lease(self):
        from app.db.models import Repository, utc_now
        github = FakeGitHub()
        app.dependency_overrides[get_github_client] = lambda: github
        with Session(self.engine) as session:
            repository = session.get(Repository, UUID(self.repository_id))
            repository.import_started_at = utc_now()
            session.commit()
        url = f"/repositories/{self.repository_id}/import"
        self.assertEqual(self.client.post(url).status_code, 409)
        with Session(self.engine) as session:
            repository = session.get(Repository, UUID(self.repository_id))
            repository.import_started_at = utc_now() - timedelta(minutes=16)
            session.commit()
        self.assertEqual(self.client.post(url).json()["status"], "completed")
        with Session(self.engine) as session:
            self.assertIsNone(session.get(Repository, UUID(self.repository_id)).import_started_at)

    def test_equal_records_at_different_locators_share_content(self):
        record = {"source_kind": "pull_request", "locator": "pr/1", "number": 1,
                  "title": "Fix", "author": "Ada", "state": "open"}
        first = self.client.post("/ingestions/records", json={"workspace_id": self.workspace_id, "item": record}).json()
        record["locator"] = "mirror/pr/1"
        second = self.client.post("/ingestions/records", json={"workspace_id": self.workspace_id, "item": record}).json()
        self.assertNotEqual(first["items"][0]["source_id"], second["items"][0]["source_id"])
        with Session(self.engine) as session:
            self.assertEqual(len(list(session.scalars(select(ContentBlob)))), 1)
            self.assertEqual(len(list(session.scalars(select(SourceVersion)))), 2)
