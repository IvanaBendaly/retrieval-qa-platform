from contextlib import AbstractContextManager
from pathlib import Path
from typing import BinaryIO, Protocol


class StorageError(Exception):
    pass


class BlobStorage(Protocol):
    def put(self, storage_key: str, source: Path) -> None: ...
    def open(self, storage_key: str) -> AbstractContextManager[BinaryIO]: ...
    def exists(self, storage_key: str) -> bool: ...
    def delete(self, storage_key: str) -> None: ...
