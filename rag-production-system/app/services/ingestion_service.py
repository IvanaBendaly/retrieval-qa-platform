from pathlib import Path
from uuid import UUID

from fastapi import UploadFile

from app.parsers.base import ParserError
from app.repositories.document_repo import (
    create_document, delete_document_record, get_document, get_storage_path,
    mark_extraction_failed, mark_processing, save_chunks, save_extraction,
)
from app.schemas.documents import DocumentDetail, DocumentUploadResponse
from app.services.extraction_service import extract_document
from app.services.chunking_service import chunk_extraction
from app.services.storage_service import save_uploaded_file


async def ingest_uploaded_document(file: UploadFile) -> DocumentUploadResponse:
    stored = await save_uploaded_file(file)
    try:
        create_document(stored)
    except Exception:
        stored.final_path.unlink(missing_ok=True)
        raise
    mark_processing(stored.document_id)
    try:
        extraction = extract_document(stored.final_path)
        chunks = chunk_extraction(extraction)
        save_extraction(stored.document_id, extraction)
        save_chunks(stored.document_id, chunks)
        return DocumentUploadResponse(**stored.model_dump(exclude={"final_path"}), status="extracted", extraction=extraction, chunks=chunks)
    except ParserError as error:
        mark_extraction_failed(stored.document_id, str(error))
        return DocumentUploadResponse(**stored.model_dump(exclude={"final_path"}), status="extraction_failed", error=str(error))


# Backwards-compatible name retained for existing integrations.
ingest_uploaded_file = ingest_uploaded_document


def reprocess_document(document_id: UUID) -> DocumentDetail:
    path = Path(get_storage_path(document_id))
    if not path.is_file():
        mark_extraction_failed(document_id, "Stored source file is missing.")
        return get_document(document_id)
    mark_processing(document_id)
    try:
        extraction = extract_document(path)
        chunks = chunk_extraction(extraction)
        save_extraction(document_id, extraction)
        save_chunks(document_id, chunks)
    except ParserError as error:
        mark_extraction_failed(document_id, str(error))
    return get_document(document_id)


def delete_document(document_id: UUID) -> None:
    Path(delete_document_record(document_id)).unlink(missing_ok=True)
