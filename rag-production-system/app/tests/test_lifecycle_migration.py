import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.models import Source, SourceKind, Workspace
from app.services.content_intake_service import ingest_source_content
from app.storage.local import LocalBlobStorage


class LifecycleMigrationTests(unittest.TestCase):
    def test_upgrade_existing_workspace_and_ingest_with_migrated_schema(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ):
            os.environ.pop("DATABASE_URL", None)
            url = f"sqlite:///{Path(directory).as_posix()}/domain.db"
            config = Config("alembic.ini")
            config.set_main_option("sqlalchemy.url", url)
            command.upgrade(config, "c31e9b731a20")
            engine = create_engine(url)
            workspace_id = uuid4()
            with engine.begin() as connection:
                connection.execute(text("INSERT INTO workspaces (id, name, created_at, updated_at) VALUES (:id, 'existing', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"), {"id": workspace_id.hex})
            command.upgrade(config, "head")
            with Session(engine, expire_on_commit=False) as session:
                workspace = session.get(Workspace, workspace_id)
                self.assertEqual(workspace.name, "existing")
                self.assertIsNone(workspace.description)
                source = Source(workspace_id=workspace_id, source_kind=SourceKind.CODE, locator="main.py")
                session.add(source)
                session.commit()
                result = ingest_source_content(session, LocalBlobStorage(Path(directory) / "blobs"),
                                               source.id, "main.py", BytesIO(b"pass"))
                self.assertEqual(result.source_version.version_number, 1)
                self.assertEqual(source.generation, 1)
            engine.dispose()
