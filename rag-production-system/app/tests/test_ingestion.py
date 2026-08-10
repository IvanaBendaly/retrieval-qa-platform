import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile

from app.api.routes.documents import _http_error, batch_upload
from app.repositories.document_repo import DuplicateDocumentError, get_document, list_documents
from app.services.ingestion_service import delete_document, ingest_uploaded_document, reprocess_document
from app.services.validation_service import FileTooLargeError


class IngestionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.patches = [
            patch("app.services.storage_service.RAW_DATA_DIR", root / "raw"),
            patch("app.services.storage_service.TEMP_DATA_DIR", root / "temp"),
            patch("app.db.database.DATABASE_PATH", root / "rag.db"),
        ]
        for item in self.patches: item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches): item.stop()
        self.temp.cleanup()

    async def test_txt_lifecycle(self):
        upload = UploadFile(filename="notes.txt", file=BytesIO(b"Portfolio-ready text."))
        result = await ingest_uploaded_document(upload)
        self.assertEqual(result.status, "extracted")
        self.assertEqual(result.extraction.text, "Portfolio-ready text.")
        self.assertTrue(result.chunks)
        self.assertEqual(result.chunks[0].source_unit_ids, [0])
        self.assertGreater(result.chunks[0].token_count, 0)
        self.assertEqual(result.document_type, "txt")
        self.assertEqual(result.version, 1)
        self.assertIsNotNone(result.uploaded_at)
        self.assertEqual(len(list_documents()), 1)
        summary = list_documents()[0]
        self.assertEqual(summary.version, 1)
        self.assertEqual(summary.document_type, "txt")
        detail = get_document(result.document_id)
        self.assertTrue(detail.chunks)
        self.assertEqual(reprocess_document(result.document_id).status, "extracted")
        delete_document(result.document_id)
        self.assertEqual(len(list_documents()), 0)

    async def test_extraction_failure_is_persisted(self):
        upload = UploadFile(filename="empty.txt", file=BytesIO(b"  \n"))
        result = await ingest_uploaded_document(upload)
        self.assertEqual(result.status, "extraction_failed")
        self.assertIn("no readable text", result.error)
        self.assertEqual(get_document(result.document_id).status, "extraction_failed")

    async def test_csv_is_normalized_to_rows(self):
        upload = UploadFile(filename="people.csv", file=BytesIO(b"name,role\nAda,Engineer\n"))
        result = await ingest_uploaded_document(upload)
        self.assertEqual(result.extraction.units[0].unit_type, "table_row")
        self.assertIn("name: Ada", result.extraction.text)
        document = get_document(result.document_id)
        self.assertEqual(document.extraction.units[0].source_location["row"], 2)

    async def test_extraction_metadata_is_persisted(self):
        upload = UploadFile(filename="notes.txt", file=BytesIO(b"\xef\xbb\xbfMetadata text."))
        result = await ingest_uploaded_document(upload)

        document = get_document(result.document_id)

        self.assertEqual(result.extraction.metadata["encoding"], "utf-8-sig")
        self.assertEqual(document.extraction.metadata["encoding"], "utf-8-sig")

    async def test_duplicate_file_is_rejected(self):
        first = UploadFile(filename="first.txt", file=BytesIO(b"Same content."))
        duplicate = UploadFile(filename="second.txt", file=BytesIO(b"Same content."))
        await ingest_uploaded_document(first)

        with self.assertRaises(DuplicateDocumentError):
            await ingest_uploaded_document(duplicate)

    async def test_batch_ingestion_reports_successes_and_failures(self):
        good = UploadFile(filename="good.txt", file=BytesIO(b"Good text."))
        empty = UploadFile(filename="empty.txt", file=BytesIO(b""))

        result = await batch_upload([good, empty])

        self.assertEqual(result.succeeded, 1)
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.items[0].status, "extracted")
        self.assertEqual(result.items[1].status, "extraction_failed")

    def test_file_too_large_maps_to_413(self):
        error = _http_error(FileTooLargeError("too large"))

        self.assertEqual(error.status_code, 413)


if __name__ == "__main__": unittest.main()
