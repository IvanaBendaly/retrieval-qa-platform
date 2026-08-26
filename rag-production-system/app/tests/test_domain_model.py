import os
import tempfile
import unittest
import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.domain import get_session
from app.db.models import Base, IngestionState, Repository, RepositoryProvider, Source, SourceKind, SourceVersion, Workspace
from app.main import app
from app.repositories.domain_repo import DomainConflictError, WorkspaceNotFoundError, create_repository, create_workspace
from app.schemas.domain import RepositoryCreate, WorkspaceCreate


class DomainModelTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine, expire_on_commit=False)

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def _workspace(self, name="platform"):
        return create_workspace(self.session, WorkspaceCreate(name=name))

    def _repository_data(self, workspace_id, external_id="github-1"):
        return RepositoryCreate(
            workspace_id=workspace_id, provider=RepositoryProvider.GITHUB,
            canonical_url=f"https://github.com/acme/{external_id}", owner="acme",
            name=external_id, default_branch="main", external_repository_id=external_id,
        )

    def test_create_workspace_and_repository(self):
        workspace = self._workspace()
        repository = create_repository(self.session, self._repository_data(workspace.id))
        self.assertEqual(repository.workspace_id, workspace.id)
        self.assertEqual(self.session.get(Repository, repository.id).workspace.name, "platform")
        self.assertIsNotNone(workspace.created_at.tzinfo)

    def test_invalid_workspace_and_duplicate_repository_are_rejected(self):
        with self.assertRaises(WorkspaceNotFoundError):
            create_repository(self.session, self._repository_data(uuid.uuid4()))
        workspace = self._workspace()
        create_repository(self.session, self._repository_data(workspace.id))
        with self.assertRaises(DomainConflictError):
            create_repository(self.session, self._repository_data(workspace.id))

    def test_source_versions_are_historical_and_immutable(self):
        workspace = self._workspace()
        source = Source(workspace_id=workspace.id, source_kind=SourceKind.LOG, locator="incident-42/app.log")
        self.session.add(source)
        self.session.flush()
        first = SourceVersion(source_id=source.id, version_number=1, content_hash="a", original_name="app.log", original_path="app.log")
        second = SourceVersion(source_id=source.id, version_number=2, content_hash="b", original_name="app.log", original_path="app.log", ingestion_state=IngestionState.READY)
        self.session.add_all([first, second])
        self.session.commit()
        source.current_version = second
        self.session.commit()
        self.assertEqual([v.version_number for v in source.versions], [1, 2])
        first.ingestion_state = IngestionState.FAILED
        first.failure_code = "PARSE_ERROR"
        self.session.commit()
        self.assertEqual(first.ingestion_state, IngestionState.FAILED)
        first.content_hash = "changed"
        with self.assertRaises(ValueError):
            self.session.commit()
        self.session.rollback()

    def test_duplicate_version_number_and_locator_are_rejected(self):
        workspace = self._workspace()
        source = Source(workspace_id=workspace.id, source_kind=SourceKind.INCIDENT, locator="INC-42")
        self.session.add(source)
        self.session.commit()
        self.session.add(Source(workspace_id=workspace.id, source_kind=SourceKind.INCIDENT, locator="INC-42"))
        with self.assertRaises((IntegrityError, ValueError)):
            self.session.commit()
        self.session.rollback()
        self.session.add_all([
            SourceVersion(source_id=source.id, version_number=1, content_hash="a", original_name="INC-42.md", original_path="incidents/INC-42.md"),
            SourceVersion(source_id=source.id, version_number=1, content_hash="b", original_name="INC-42.md", original_path="incidents/INC-42.md"),
        ])
        with self.assertRaises((IntegrityError, ValueError)):
            self.session.commit()
        self.session.rollback()

    def test_current_version_cannot_belong_to_another_source(self):
        workspace = self._workspace()
        one = Source(workspace_id=workspace.id, source_kind=SourceKind.CODE, locator="one.py")
        two = Source(workspace_id=workspace.id, source_kind=SourceKind.CODE, locator="two.py")
        self.session.add_all([one, two]); self.session.flush()
        version = SourceVersion(source_id=two.id, version_number=1, content_hash="x", original_name="two.py", original_path="two.py")
        self.session.add(version); self.session.commit()
        one.current_version_id = version.id
        with self.assertRaises((IntegrityError, ValueError)):
            self.session.commit()
        self.session.rollback()

    def test_source_repository_must_belong_to_same_workspace(self):
        first_workspace = self._workspace("first")
        second_workspace = self._workspace("second")
        repository = create_repository(self.session, self._repository_data(second_workspace.id))
        self.session.add(Source(
            workspace_id=first_workspace.id,
            repository_id=repository.id,
            source_kind=SourceKind.CODE,
            locator="src/main.py",
        ))
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()

    def test_missing_provenance_and_invalid_kind_are_rejected(self):
        workspace = self._workspace()
        source = Source(workspace_id=workspace.id, source_kind=SourceKind.CODE, locator="main.py")
        self.session.add(source); self.session.flush()
        self.session.add(SourceVersion(source_id=source.id, version_number=1, content_hash="x", original_name=None, original_path="main.py"))
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()
        with self.assertRaises((LookupError, ValueError)):
            SourceKind("video")

    def test_transaction_rollback_leaves_no_partial_rows(self):
        workspace = Workspace(name="rolled-back")
        self.session.add(workspace); self.session.flush()
        self.session.add(Repository(workspace_id=uuid.uuid4(), provider=RepositoryProvider.GITHUB, canonical_url="https://github.com/x/y", owner="x", name="y", default_branch="main", external_repository_id="x-y"))
        with self.assertRaises(IntegrityError):
            self.session.commit()
        self.session.rollback()
        self.assertIsNone(self.session.scalar(select(Workspace).where(Workspace.name == "rolled-back")))

    def test_database_unavailable_is_explicit(self):
        engine = create_engine("sqlite:///Z:/definitely/missing/domain.db")
        with self.assertRaises(OperationalError):
            with engine.connect():
                pass


class MigrationTests(unittest.TestCase):
    def test_migration_builds_schema_from_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "domain.db"
            config = Config("alembic.ini")
            config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
            previous = os.environ.pop("DATABASE_URL", None)
            try:
                command.upgrade(config, "head")
            finally:
                if previous is not None:
                    os.environ["DATABASE_URL"] = previous
            engine = create_engine(f"sqlite:///{database.as_posix()}")
            tables = set(inspect(engine).get_table_names())
            engine.dispose()
            self.assertTrue({"workspaces", "repositories", "sources", "source_versions"}.issubset(tables))


class DomainApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)

        def test_session():
            with Session(self.engine, expire_on_commit=False) as session:
                yield session

        app.dependency_overrides[get_session] = test_session
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def test_workspace_and_repository_http_contract(self):
        workspace_response = self.client.post("/workspaces", json={"name": "incident-platform"})
        self.assertEqual(workspace_response.status_code, 201)
        workspace = workspace_response.json()
        self.assertEqual(workspace["name"], "incident-platform")

        repository_payload = {
            "workspace_id": workspace["id"], "provider": "github",
            "canonical_url": "https://github.com/acme/payments", "owner": "acme",
            "name": "payments", "default_branch": "main",
            "external_repository_id": "repo-100",
        }
        repository_response = self.client.post("/repositories", json=repository_payload)
        self.assertEqual(repository_response.status_code, 201)
        self.assertEqual(repository_response.json()["workspace_id"], workspace["id"])

        with Session(self.engine) as session:
            self.assertEqual(session.scalar(select(Workspace).where(Workspace.id == uuid.UUID(workspace["id"]))).name, "incident-platform")
            self.assertEqual(session.scalar(select(Repository)).external_repository_id, "repo-100")

    def test_http_validation_not_found_and_duplicate_mapping(self):
        invalid = self.client.post("/workspaces", json={"name": "   "})
        self.assertEqual(invalid.status_code, 422)

        missing_workspace = self.client.post("/repositories", json={
            "workspace_id": str(uuid.uuid4()), "provider": "github",
            "canonical_url": "https://github.com/acme/missing", "owner": "acme",
            "name": "missing", "default_branch": "main", "external_repository_id": "missing",
        })
        self.assertEqual(missing_workspace.status_code, 404)

        first = self.client.post("/workspaces", json={"name": "duplicate"})
        self.assertEqual(first.status_code, 201)
        duplicate = self.client.post("/workspaces", json={"name": "duplicate"})
        self.assertEqual(duplicate.status_code, 409)


if __name__ == "__main__":
    unittest.main()
