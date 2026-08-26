from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import health, documents, repositories, workspaces

app = FastAPI(
    title="Production RAG System",
    version="0.1.0",
)

app.include_router(health.router, prefix="/health", tags=["Health"])
app.include_router(documents.router, prefix="/documents", tags=["Documents"])
app.include_router(workspaces.router, prefix="/workspaces", tags=["Workspaces"])
app.include_router(repositories.router, prefix="/repositories", tags=["Repositories"])

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

@app.get("/", include_in_schema=False)
def upload_dashboard():
    return FileResponse(STATIC_DIR / "index.html")
