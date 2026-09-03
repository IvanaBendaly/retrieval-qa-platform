import json
import tempfile
import unittest
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.domain import get_session
from app.db.models import Base, Source, SourceKind, SourceVersion
from app.main import app
from app.storage.dependencies import get_blob_storage
from app.storage.local import LocalBlobStorage


class IngestionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.storage = LocalBlobStorage(Path(self.temp.name) / "blobs")

        def test_session():
            with Session(self.engine, expire_on_commit=False) as session:
                yield session

        app.dependency_overrides[get_session] = test_session
        app.dependency_overrides[get_blob_storage] = lambda: self.storage
        self.client = TestClient(app)
        workspace = self.client.post("/workspaces", json={"name": "ingestion-tests"}).json()
        self.workspace_id = workspace["id"]
        repository = self.client.post("/repositories", json={
            "workspace_id": self.workspace_id,
            "provider": "github",
            "canonical_url": "https://github.com/acme/payments",
            "owner": "acme",
            "name": "payments",
            "default_branch": "main",
            "external_repository_id": "payments-1",
        }).json()
        self.repository_id = repository["id"]

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.engine.dispose()
        self.temp.cleanup()

    def _file_batch(self, entries):
        manifest = {
            "workspace_id": self.workspace_id,
            "repository_id": self.repository_id,
            "items": [entry[0] for entry in entries],
        }
        files = [("files", (entry[1], entry[2], "text/plain")) for entry in entries]
        return self.client.post(
            "/ingestions/files/batch", data={"manifest": json.dumps(manifest)}, files=files,
        )

    def test_all_file_categories_are_ingested_and_classified(self):
        entries = [
            ({"locator": "src/payment.py"}, "payment.py", b"def pay():\n    pass\n"),
            ({"locator": "tests/test_payment.py"}, "test_payment.py", b"def test_pay():\n    pass\n"),
            ({"locator": "docs/architecture.md"}, "architecture.md", b"# Architecture\n"),
            ({"locator": "logs/app.log"}, "app.log", b"ERROR unavailable\n"),
            ({"locator": "traces/payment.trace"}, "payment.trace", b"ValueError: bad\n"),
            ({"locator": "incidents/INC-42.md"}, "INC-42.md", b"# Incident 42\n"),
            ({"locator": "runbooks/payments.md"}, "payments.md", b"# Payments runbook\n"),
        ]
        response = self._file_batch(entries)
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["mode"], "batch")
        self.assertEqual(body["status"], "completed")
        self.assertEqual(body["succeeded_items"], 7)
        with Session(self.engine) as session:
            kinds = set(session.scalars(select(Source.source_kind)))
        self.assertEqual(kinds, {
            SourceKind.CODE, SourceKind.TEST, SourceKind.DOCUMENTATION, SourceKind.LOG,
            SourceKind.STACK_TRACE, SourceKind.INCIDENT, SourceKind.RUNBOOK,
        })

    def test_structured_record_schemas_and_metadata_persistence(self):
        payload = {
            "workspace_id": self.workspace_id,
            "repository_id": self.repository_id,
            "items": [
                {"source_kind": "log", "locator": "log/api", "service": "api", "entries": [{"level": "ERROR", "message": "down"}]},
                {"source_kind": "stack_trace", "locator": "trace/1", "exception_type": "ValueError", "exception_message": "bad", "frames": [{"function": "pay", "file": "payment.py", "line": 4}]},
                {"source_kind": "incident", "locator": "INC-1", "title": "Outage", "summary": "API unavailable", "occurred_at": "2026-01-02T03:04:05Z", "severity": "sev1"},
                {"source_kind": "commit", "locator": "commit/abcdef1", "sha": "abcdef1234567", "author": "Ada", "message": "change", "committed_at": "2026-01-02T03:04:05Z"},
                {"source_kind": "pull_request", "locator": "pr/42", "number": 42, "title": "Fix", "state": "merged", "author": "Lin", "url": "https://github.com/acme/payments/pull/42"},
                {"source_kind": "deployment", "locator": "deploy/9", "deployment_id": "9", "version": "v2", "deployed_at": "2026-01-02T03:04:05Z", "status": "succeeded", "environment": "production"},
            ],
        }
        response = self.client.post("/ingestions/records/batch", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["mode"], "batch")
        self.assertEqual(response.json()["succeeded_items"], 6)
        with Session(self.engine) as session:
            joined_versions = select(SourceVersion).join(Source, SourceVersion.source_id == Source.id)
            commit = session.scalar(joined_versions.where(Source.source_kind == SourceKind.COMMIT))
            pull_request = session.scalar(joined_versions.where(Source.source_kind == SourceKind.PULL_REQUEST))
            deployment = session.scalar(joined_versions.where(Source.source_kind == SourceKind.DEPLOYMENT))
            self.assertEqual(commit.commit_sha, "abcdef1234567")
            self.assertEqual(commit.extra_metadata["author"], "Ada")
            self.assertEqual(pull_request.extra_metadata["number"], 42)
            self.assertEqual(deployment.environment, "production")
            self.assertEqual(deployment.extra_metadata["version"], "v2")

    def test_mixed_batch_duplicate_and_unknown_file_have_distinct_states(self):
        response = self._file_batch([
            ({"locator": "src/payment.py"}, "payment.py", b"print('same')\n"),
            ({"locator": "src/payment.py"}, "payment.py", b"print('same')\n"),
            ({"locator": "assets/archive.bin"}, "archive.bin", b"not supported"),
        ])
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["status"], "partial")
        self.assertEqual((body["succeeded_items"], body["duplicate_items"], body["failed_items"]), (1, 1, 1))
        self.assertEqual([item["status"] for item in body["items"]], ["succeeded", "duplicate", "failed"])
        self.assertEqual(body["items"][2]["error_code"], "UNKNOWN_FILE_TYPE")

    def test_explicit_kind_invalid_content_and_ownership_failures(self):
        empty = self.client.post(
            "/ingestions/files",
            data={"workspace_id": self.workspace_id, "locator": "logs/empty.txt", "source_kind": "log"},
            files={"file": ("empty.txt", b"", "text/plain")},
        )
        self.assertEqual(empty.status_code, 201)
        self.assertEqual(empty.json()["mode"], "single")
        self.assertEqual(empty.json()["items"][0]["error_code"], "EMPTY_CONTENT")

        wrong_owner = self.client.post(
            "/ingestions/files",
            data={"workspace_id": str(uuid.uuid4()), "repository_id": self.repository_id, "locator": "main.py"},
            files={"file": ("main.py", b"print(1)\n", "text/plain")},
        )
        self.assertEqual(wrong_owner.status_code, 404)

        unsupported_override = self.client.post(
            "/ingestions/files",
            data={"workspace_id": self.workspace_id, "locator": "commit.json", "source_kind": "commit"},
            files={"file": ("commit.json", b"{}", "application/json")},
        )
        self.assertEqual(unsupported_override.status_code, 201)
        self.assertEqual(unsupported_override.json()["items"][0]["error_code"], "UNSUPPORTED_FILE")

    def test_malformed_json_records_and_file_manifest_are_rejected_at_boundary(self):
        malformed_record = self.client.post("/ingestions/records", content=b"{", headers={"content-type": "application/json"})
        self.assertEqual(malformed_record.status_code, 422)
        invalid_incident = self.client.post("/ingestions/records", json={
            "workspace_id": self.workspace_id,
            "item": {"source_kind": "incident", "locator": "INC-2", "title": "Missing required fields"},
        })
        self.assertEqual(invalid_incident.status_code, 422)
        bad_manifest = self.client.post(
            "/ingestions/files/batch", data={"manifest": "{"},
            files=[("files", ("a.py", b"pass\n", "text/plain"))],
        )
        self.assertEqual(bad_manifest.status_code, 422)


if __name__ == "__main__":
    unittest.main()
