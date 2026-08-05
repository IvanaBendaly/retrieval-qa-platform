import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile

from app.parsers.base import EmptyExtractedTextError
from app.services.ingestion_service import ingest_uploaded_file


class IngestionTests(unittest.IsolatedAsyncioTestCase):
    async def test_txt_upload_is_stored_and_extracted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            raw_dir = Path(directory) / "raw"
            temp_dir = Path(directory) / "temp"
            upload = UploadFile(
                filename="notes.txt",
                file=BytesIO(b"  Portfolio-ready text.  "),
            )

            with (
                patch("app.services.storage_service.RAW_DATA_DIR", raw_dir),
                patch("app.services.storage_service.TEMP_DATA_DIR", temp_dir),
                patch("app.services.ingestion_service.RAW_DATA_DIR", raw_dir),
            ):
                result = await ingest_uploaded_file(upload)

            self.assertEqual(result.status, "extracted")
            self.assertIsNotNone(result.extraction)
            self.assertEqual(result.extraction.text, "Portfolio-ready text.")
            self.assertTrue((raw_dir / result.stored_filename).is_file())

    async def test_format_without_parser_remains_uploaded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            raw_dir = Path(directory) / "raw"
            temp_dir = Path(directory) / "temp"
            upload = UploadFile(
                filename="report.pdf",
                file=BytesIO(b"not a real PDF yet"),
            )

            with (
                patch("app.services.storage_service.RAW_DATA_DIR", raw_dir),
                patch("app.services.storage_service.TEMP_DATA_DIR", temp_dir),
                patch("app.services.ingestion_service.RAW_DATA_DIR", raw_dir),
            ):
                result = await ingest_uploaded_file(upload)

            self.assertEqual(result.status, "uploaded")
            self.assertIsNone(result.extraction)
            self.assertTrue((raw_dir / result.stored_filename).is_file())

    async def test_extraction_failure_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            raw_dir = Path(directory) / "raw"
            temp_dir = Path(directory) / "temp"
            upload = UploadFile(
                filename="empty.txt",
                file=BytesIO(b"  \n\t"),
            )

            with (
                patch("app.services.storage_service.RAW_DATA_DIR", raw_dir),
                patch("app.services.storage_service.TEMP_DATA_DIR", temp_dir),
                patch("app.services.ingestion_service.RAW_DATA_DIR", raw_dir),
            ):
                with self.assertRaises(EmptyExtractedTextError):
                    await ingest_uploaded_file(upload)


if __name__ == "__main__":
    unittest.main()