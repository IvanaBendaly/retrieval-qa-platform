import os
from functools import lru_cache
from pathlib import Path

from app.storage.local import LocalBlobStorage


@lru_cache
def get_blob_storage() -> LocalBlobStorage:
    return LocalBlobStorage(Path(os.getenv("BLOB_STORAGE_ROOT", "data/blobs")))
