from typing import Literal
from uuid import UUID
from pathlib import Path
from pydantic import BaseModel
from app.schemas.extraction import ExtractionResult


class StoredDocument(BaseModel):
    document_id: UUID
    original_filename: str
    stored_filename: str
    size_bytes: int
    content_hash: str
    final_path: Path

class DocumentUploadResponse(BaseModel):
    document_id: UUID
    original_filename: str
    stored_filename: str
    size_bytes: int
    content_hash: str
    status: Literal["uploaded", "extracted"]
    extraction: ExtractionResult | None = None