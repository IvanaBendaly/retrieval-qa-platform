import logging
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status

from app.repositories.document_repo import (
    DocumentNotFoundError, DuplicateDocumentError, get_document, list_documents,
)
from app.schemas.documents import (
    BatchUploadResponse, DocumentDetail, DocumentListResponse, DocumentUploadResponse,
)
from app.services.ingestion_service import delete_document, ingest_uploaded_document, reprocess_document
from app.services.validation_service import FileTooLargeError, FileValidationError, UnsupportedFileTypeError

logger = logging.getLogger(__name__)
router = APIRouter()


def _http_error(error: Exception) -> HTTPException:
    if isinstance(error, DocumentNotFoundError): code = status.HTTP_404_NOT_FOUND
    elif isinstance(error, DuplicateDocumentError): code = status.HTTP_409_CONFLICT
    elif isinstance(error, FileTooLargeError): code = status.HTTP_413_CONTENT_TOO_LARGE
    elif isinstance(error, UnsupportedFileTypeError): code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    elif isinstance(error, FileValidationError): code = status.HTTP_400_BAD_REQUEST
    else:
        logger.exception("Unexpected document operation failure")
        code = status.HTTP_500_INTERNAL_SERVER_ERROR
    return HTTPException(code, str(error) if code != status.HTTP_500_INTERNAL_SERVER_ERROR else "An unexpected document error occurred.")


@router.post("/upload", response_model=DocumentUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(file: UploadFile = File(...)):
    try:
        return await ingest_uploaded_document(file)
    except Exception as error: raise _http_error(error) from error


@router.post("/batch", response_model=BatchUploadResponse, status_code=status.HTTP_207_MULTI_STATUS)
async def batch_upload(files: list[UploadFile] = File(...)):
    if not files: raise HTTPException(status.HTTP_400_BAD_REQUEST, "At least one file is required.")
    items = []
    for file in files:
        try:
            items.append(await ingest_uploaded_document(file))
        except Exception as error:
            items.append(DocumentUploadResponse(
                document_id=UUID(int=0), original_filename=file.filename or "unknown",
                stored_filename="", size_bytes=0, content_hash="", status="extraction_failed", error=str(error)))
    succeeded = sum(item.status == "extracted" for item in items)
    return BatchUploadResponse(items=items, succeeded=succeeded, failed=len(items) - succeeded)


@router.get("", response_model=DocumentListResponse)
def documents_list():
    items = list_documents()
    return DocumentListResponse(items=items, total=len(items))


@router.get("/{document_id}", response_model=DocumentDetail)
def document_status(document_id: UUID):
    try: return get_document(document_id)
    except Exception as error: raise _http_error(error) from error


@router.post("/{document_id}/reprocess", response_model=DocumentDetail)
def reprocess(document_id: UUID):
    try: return reprocess_document(document_id)
    except Exception as error: raise _http_error(error) from error


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(document_id: UUID):
    try: delete_document(document_id)
    except Exception as error: raise _http_error(error) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)
