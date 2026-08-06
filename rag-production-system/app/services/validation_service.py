from fastapi import UploadFile

from app.core.file_utils import get_file_extension


ALLOWED_EXTENSIONS = {
    ".pdf",
    ".txt",
    ".md",
    ".markdown",
    ".docx",
    ".html",
    ".htm",
    ".csv",
    ".json",
}

MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024


class FileValidationError(Exception):
    pass


class MissingFilenameError(FileValidationError):
    pass


class UnsupportedFileTypeError(FileValidationError):
    pass


class EmptyFileError(FileValidationError):
    pass


class FileTooLargeError(FileValidationError):
    pass


def validate_file_metadata(file: UploadFile) -> str:
    if not file.filename:
        raise MissingFilenameError("File must have a filename.")

    extension = get_file_extension(file.filename)

    if not extension or extension not in ALLOWED_EXTENSIONS:
        raise UnsupportedFileTypeError(
            f"Unsupported file type '{extension}'. "
            f"Allowed extensions are: {sorted(ALLOWED_EXTENSIONS)}."
        )

    return extension
