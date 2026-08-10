import hashlib
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from app.core.file_utils import ensure_directory_exists
from app.schemas.documents import StoredDocument
from app.services.validation_service import (
    EmptyFileError,
    FileTooLargeError,
    MAX_FILE_SIZE_BYTES,
    validate_file_metadata,
)


RAW_DATA_DIR = Path("data/raw")
TEMP_DATA_DIR = Path("data/temp")

UPLOAD_CHUNK_SIZE_BYTES = 1024 * 1024  # 1 MB


async def save_uploaded_file(
    file: UploadFile,
) -> StoredDocument:
    extension = validate_file_metadata(file)
    document_type = extension.lstrip(".")

    ensure_directory_exists(RAW_DATA_DIR)
    ensure_directory_exists(TEMP_DATA_DIR)

    document_id = uuid4()

    stored_filename = f"{document_id}{extension}"
    final_path = RAW_DATA_DIR / stored_filename
    temporary_path = TEMP_DATA_DIR / f"{document_id}.uploading"

    total_bytes = 0
    sha256 = hashlib.sha256()

    try:
        with temporary_path.open("xb") as temporary_file:
            while chunk := await file.read(UPLOAD_CHUNK_SIZE_BYTES):
                total_bytes += len(chunk)

                if total_bytes > MAX_FILE_SIZE_BYTES:
                    raise FileTooLargeError(
                        "File exceeds the 20 MB upload limit."
                    )

                sha256.update(chunk)
                temporary_file.write(chunk)

        if total_bytes == 0:
            raise EmptyFileError("Uploaded file cannot be empty.")

        temporary_path.replace(final_path)

        return StoredDocument(
            document_id=document_id,
            original_filename=file.filename,
            stored_filename=stored_filename,
            document_type=document_type,
            size_bytes=total_bytes,
            content_hash=sha256.hexdigest(),
            final_path=final_path,
            uploaded_at=datetime.now(timezone.utc),
        )

    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

    finally:
        await file.close()
