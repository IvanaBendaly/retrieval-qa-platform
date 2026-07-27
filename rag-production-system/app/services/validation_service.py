from fastapi import UploadFile

from app.core.file_utils import get_file_extension

ALLOWED_EXTENSIONS = {
    ".pdf",
    ".txt",
    ".md",
    ".docx",
    ".html",
    ".csv",
    ".json",
}

MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024 # 20 MB

class FileValidationError(Exception):
    pass

async def validate_uploaded_file(file: UploadFile) -> None:
    if not file.filename:
        raise FileValidationError("File must have a filename")\

    extension = get_file_extension(file.filename)
    if not extension or extension not in ALLOWED_EXTENSIONS:
        raise FileValidationError(f"Unsupported file type '{extension}'. Extension must be one of the following '{sorted(ALLOWED_EXTENSIONS)} ")

    contents = await file.read()

    if len(contents) == 0:
        raise FileValidationError(" file empty ")

    if len(contents) >  MAX_FILE_SIZE_BYTES:
        raise FileValidationError(" file very big ")

    # Resetting pointer
    await file.seek(0)
    

