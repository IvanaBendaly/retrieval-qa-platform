from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class DocumentUploadResponse(BaseModel):
    document_id: UUID
    original_filename: str
    stored_filename: str
    size_bytes: int
    content_hash: str
    status: Literal["uploaded"]