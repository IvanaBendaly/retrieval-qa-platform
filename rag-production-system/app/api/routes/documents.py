import logging

from fastapi import APIRouter, File, HTTPException, UploadFile, status

from app.schemas.documents import DocumentUploadResponse
from app.services.ingestion_service import ingest_uploaded_document
from app.services.validation_service import (
    EmptyFileError,
    FileTooLargeError,
    FileValidationError,
    UnsupportedFileTypeError,
)
from app.parsers.base import ParserError


logger = logging.getLogger(__name__)

router = APIRouter()

@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: UploadFile = File(...),
) -> DocumentUploadResponse:
    try:
        return await ingest_uploaded_document(file)

    except ParserError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    except FileTooLargeError as error:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(error),
        ) from error

    except UnsupportedFileTypeError as error:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=str(error),
        ) from error

    except (EmptyFileError, FileValidationError) as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    except Exception as error:
        logger.exception("Unexpected document ingestion failure")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected error occurred while processing the document.",
        ) from error