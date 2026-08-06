from datetime import datetime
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
    status: Literal["uploaded", "processing", "extracted", "extraction_failed"]
    extraction: ExtractionResult | None = None
    error: str | None = None


class DocumentSummary(BaseModel):
    document_id: UUID
    original_filename: str
    document_type: str
    size_bytes: int
    status: Literal["uploaded", "processing", "extracted", "extraction_failed"]
    title: str | None = None
    error: str | None = None
    uploaded_at: datetime


class DocumentDetail(DocumentSummary):
    content_hash: str
    extraction: ExtractionResult | None = None


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    total: int


class BatchUploadResponse(BaseModel):
    items: list[DocumentUploadResponse]
    succeeded: int
    failed: int
