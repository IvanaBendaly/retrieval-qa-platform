from datetime import datetime
from typing import Literal
from uuid import UUID
from pathlib import Path
from pydantic import BaseModel, Field
from app.schemas.chunking import TextChunk
from app.schemas.extraction import ExtractionResult


class StoredDocument(BaseModel):
    document_id: UUID
    original_filename: str
    stored_filename: str
    document_type: str
    size_bytes: int
    content_hash: str
    final_path: Path
    uploaded_at: datetime
    version: int = 1

class DocumentUploadResponse(BaseModel):
    document_id: UUID
    original_filename: str
    stored_filename: str
    document_type: str | None = None
    size_bytes: int
    content_hash: str
    uploaded_at: datetime | None = None
    version: int = 1
    status: Literal["uploaded", "processing", "extracted", "extraction_failed"]
    extraction: ExtractionResult | None = None
    chunks: list[TextChunk] = Field(default_factory=list)
    error: str | None = None


class DocumentSummary(BaseModel):
    document_id: UUID
    original_filename: str
    document_type: str
    size_bytes: int
    status: Literal["uploaded", "processing", "extracted", "extraction_failed"]
    title: str | None = None
    author: str | None = None
    version: int = 1
    error: str | None = None
    uploaded_at: datetime


class DocumentDetail(DocumentSummary):
    content_hash: str
    extraction: ExtractionResult | None = None
    chunks: list[TextChunk] = Field(default_factory=list)


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    total: int


class BatchUploadResponse(BaseModel):
    items: list[DocumentUploadResponse]
    succeeded: int
    failed: int
