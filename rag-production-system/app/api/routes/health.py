from fastapi import APIRouter

router = APIRouter()

@router.get("")
def health_check():
    return{
        "status": "ok",
        "message": "RAG BACKEND IS ACCESSIBLE"
    }