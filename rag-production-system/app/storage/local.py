import os
import shutil
import uuid
from contextlib import AbstractContextManager
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from app.storage.base import StorageError


class LocalBlobStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def _path(self, storage_key: str) -> Path:
        key = PurePosixPath(storage_key)
        if key.is_absolute() or ".." in key.parts or not key.parts:
            raise StorageError("Invalid storage key.")
        path = self.root.joinpath(*key.parts).resolve()
        if path != self.root and self.root not in path.parents:
            raise StorageError("Storage key escapes the configured namespace.")
        return path

    def put(self, storage_key: str, source: Path) -> None:
        destination = self._path(storage_key)
        temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.uploading")
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as reader, temporary.open("xb") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)
                writer.flush()
                os.fsync(writer.fileno())
            os.replace(temporary, destination)
        except OSError as error:
            temporary.unlink(missing_ok=True)
            raise StorageError("Blob storage write failed.") from error

    def open(self, storage_key: str) -> AbstractContextManager[BinaryIO]:
        try:
            return self._path(storage_key).open("rb")
        except OSError as error:
            raise StorageError("Blob storage read failed.") from error

    def exists(self, storage_key: str) -> bool:
        return self._path(storage_key).is_file()

    def delete(self, storage_key: str) -> None:
        try:
            self._path(storage_key).unlink(missing_ok=True)
        except OSError as error:
            raise StorageError("Blob storage deletion failed.") from error
