import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile

from app.repositories.document_repo import get_document, list_documents
from app.services.ingestion_service import delete_document, ingest_uploaded_document, reprocess_document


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
        self.assertEqual(len(list_documents()), 1)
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


if __name__ == "__main__": unittest.main()
