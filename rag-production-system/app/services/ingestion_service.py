from fastapi import UploadFile

from app.schemas.documents import DocumentUploadResponse
from app.services.extraction_service import extract_document
from app.services.storage_service import save_uploaded_file


async def ingest_uploaded_document(
    file: UploadFile,
) -> DocumentUploadResponse:
    stored = await save_uploaded_file(file)

    extraction = extract_document(stored.final_path)

    return DocumentUploadResponse(
        document_id=stored.document_id,
        original_filename=stored.original_filename,
        stored_filename=stored.stored_filename,
        size_bytes=stored.size_bytes,
        content_hash=stored.content_hash,
        status="extracted",
        extraction=extraction,
    )