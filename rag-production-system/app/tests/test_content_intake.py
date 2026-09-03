import hashlib
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import Base, ContentBlob, Source, SourceKind, SourceVersion, Workspace
from app.services.content_intake_service import (
    ContentTooLargeError, EmptyContentError, InvalidFilenameError,
    InvalidTextContentError, UnsupportedContentError, ingest_source_content,
)
from app.storage.base import StorageError
from app.storage.local import LocalBlobStorage


class InterruptedStream:
    def __init__(self):
        self.reads = 0

    def read(self, size=-1):
        self.reads += 1
        if self.reads == 1:
            return b"partial"
        raise OSError("connection interrupted")


class UnavailableStorage:
    def exists(self, storage_key):
        return False

    def put(self, storage_key, source):
        raise StorageError("unavailable")

    def open(self, storage_key):
        raise StorageError("unavailable")

    def delete(self, storage_key):
        pass


class ContentIntakeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.engine = create_engine(f"sqlite:///{(root / 'domain.db').as_posix()}")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine, expire_on_commit=False)
        self.storage = LocalBlobStorage(root / "blobs")
        workspace = Workspace(name="platform")
        self.session.add(workspace)
        self.session.flush()
        self.first = Source(workspace_id=workspace.id, source_kind=SourceKind.CODE, locator="src/payment.py")
        self.second = Source(workspace_id=workspace.id, source_kind=SourceKind.CODE, locator="src/refund.py")
        self.session.add_all([self.first, self.second])
        self.session.commit()
        self.stage_dir = root / "staging"
        self.stage_dir.mkdir()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()
        self.temp.cleanup()

    def _ingest(self, source, filename, content, **kwargs):
        return ingest_source_content(self.session, self.storage, source.id, filename, BytesIO(content), **kwargs)

    def test_valid_content_is_hashed_streamed_and_persisted(self):
        content = b"def charge():\n    return True\n"
        result = self._ingest(self.first, "payment.py", content)
        expected_hash = hashlib.sha256(content).hexdigest()
        self.assertEqual(result.content_blob.content_hash, expected_hash)
        self.assertEqual(result.content_blob.size_bytes, len(content))
        self.assertEqual(result.source_version.content_blob_hash, expected_hash)
        self.assertEqual(result.source_version.original_path, "src/payment.py")
        with self.storage.open(result.content_blob.storage_key) as stored:
            self.assertEqual(stored.read(), content)

    def test_size_boundary_empty_and_invalid_content(self):
        accepted = self._ingest(self.first, "payment.py", b"1234", max_size_bytes=4)
        self.assertEqual(accepted.content_blob.size_bytes, 4)
        with self.assertRaises(ContentTooLargeError):
            self._ingest(self.second, "refund.py", b"12345", max_size_bytes=4)
        with self.assertRaises(EmptyContentError):
            self._ingest(self.second, "refund.py", b"")
        with self.assertRaises(InvalidTextContentError):
            self._ingest(self.second, "refund.py", b"\xff\xfe\x00")
        with self.assertRaises(UnsupportedContentError):
            self._ingest(self.second, "refund.exe", b"hello")

    def test_dangerous_filenames_are_rejected_before_storage(self):
        for filename in ("../payment.py", "folder/payment.py", "folder\\payment.py", "/payment.py"):
            with self.subTest(filename=filename), self.assertRaises(InvalidFilenameError):
                self._ingest(self.first, filename, b"safe")
        self.assertFalse(self.storage.root.exists())

    def test_duplicate_semantics_preserve_sources_and_deduplicate_blob(self):
        content = b"same bytes"
        first = self._ingest(self.first, "payment.py", content)
        duplicate = self._ingest(self.first, "payment.py", content)
        second_source = self._ingest(self.second, "refund.py", content)
        changed = self._ingest(self.first, "payment.py", b"changed bytes")

        self.assertFalse(first.duplicate)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.source_version.id, first.source_version.id)
        self.assertNotEqual(second_source.source_version.source_id, first.source_version.source_id)
        self.assertEqual(second_source.content_blob.content_hash, first.content_blob.content_hash)
        self.assertEqual(changed.source_version.version_number, 2)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(ContentBlob)), 2)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(SourceVersion)), 3)

    def test_interrupted_stream_and_unavailable_storage_leave_no_orphans(self):
        original_mkstemp = tempfile.mkstemp

        def local_mkstemp(suffix):
            return original_mkstemp(suffix=suffix, dir=self.stage_dir)

        with patch("app.services.content_intake_service.tempfile.mkstemp", side_effect=local_mkstemp):
            with self.assertRaises(OSError):
                ingest_source_content(self.session, self.storage, self.first.id, "payment.py", InterruptedStream())
        self.assertEqual(list(self.stage_dir.iterdir()), [])
        self.assertEqual(self.session.scalar(select(func.count()).select_from(ContentBlob)), 0)

        with self.assertRaises(StorageError):
            ingest_source_content(self.session, UnavailableStorage(), self.first.id, "payment.py", BytesIO(b"valid"))
        self.assertEqual(self.session.scalar(select(func.count()).select_from(ContentBlob)), 0)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(SourceVersion)), 0)

    def test_atomic_storage_failure_removes_temporary_object(self):
        source = Path(self.temp.name) / "source"
        source.write_bytes(b"content")
        with patch("app.storage.local.os.replace", side_effect=OSError("disk failure")):
            with self.assertRaises(StorageError):
                self.storage.put("blobs/sha256/aa/value", source)
        destination = self.storage.root / "blobs" / "sha256" / "aa"
        self.assertEqual(list(destination.iterdir()), [])

    def test_metadata_failure_rolls_back_rows_and_new_blob(self):
        with patch.object(self.session, "commit", side_effect=SQLAlchemyError("database unavailable")):
            with self.assertRaises(Exception):
                self._ingest(self.first, "payment.py", b"valid content")
        self.assertEqual(self.session.scalar(select(func.count()).select_from(ContentBlob)), 0)
        self.assertEqual(self.session.scalar(select(func.count()).select_from(SourceVersion)), 0)
        self.assertFalse(any(path.is_file() for path in self.storage.root.rglob("*")) if self.storage.root.exists() else False)


if __name__ == "__main__":
    unittest.main()
