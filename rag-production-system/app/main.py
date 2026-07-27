from fastapi import FastAPI

from app.api.routes import health, documents

app = FastAPI(
    title="Production RAG System",
    version="0.1.0",
)

app.include_router(health.router, prefix="/health", tags=["Health"])
app.include_router(documents.router, prefix="/documents", tags=["Documents"])