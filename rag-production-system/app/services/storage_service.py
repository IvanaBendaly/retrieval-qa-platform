from fastapi import UploadFile, Path
from uuid import uuid4

from app.core.file_utils import (
    ensure_directory_exists,
    sanitize_filename,
    calculate_file_hash
)

RAW_DATA_DIR = Path("data/raw")


async def save_uploaded_file(file: UploadFile) -> dict:
    ensure_directory_exists(RAW_DATA_DIR)
    safe_name = sanitize_filename(file.filename or "uploaded_file")

    unique_name = f"{uuid4()}_{safe_name}"

    file_path = RAW_DATA_DIR / unique_name

    with file_path.open("wb") as buffer:
        while chunk := await file.read(1024 * 1024):
            buffer.write(chunk)

    file_hash = calculate_file_hash(file_path)

    return {
        "original_filename": file.filename,
        "stored_filename": unique_name,
        "file_path": str(file_path),
        "file_size_bytes": file_path.stat().st_size,
        "content_hash": file_hash,
    }