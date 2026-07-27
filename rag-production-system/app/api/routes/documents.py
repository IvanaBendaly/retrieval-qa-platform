from fastapi import APIRouter, status, File, UploadFile, HTTPException
from app.services.validation_service import (validate_uploaded_file, FileValidationError )
from app.services.storage_service import save_uploaded_file

router = APIRouter()

router.post("/upload", status_code= status.HTTP_201_CREATED)
async def upload_document(file: UploadFile = File(...)):
    try:
        await validate_uploaded_file(file)
        saved_file = save_uploaded_file(file)

        return {
            "message": "File saved successfully",
            "document": saved_file
        }

    except FileValidationError as error:
        raise HTTPException(
            status_code= status.HTTP_400_BAD_REQUEST,
            detail= str(error)
        )
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unexpected upload error: {str(error)}",
        )
