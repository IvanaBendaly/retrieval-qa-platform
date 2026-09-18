from app.api.body_limits import BodyLimitMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from app.storage.base import StorageError
from app.services.source_lifecycle import LifecycleConflict
from fastapi import FastAPI

from app.api.routes import ingestions, repositories, workspaces, sources

app = FastAPI(
    title="Production Knowledge System",
    version="0.1.0",
)

app.include_router(workspaces.router, prefix="/workspaces", tags=["Workspaces"])
app.include_router(repositories.router, prefix="/repositories", tags=["Repositories"])
app.include_router(ingestions.router, prefix="/ingestions", tags=["Ingestion"])

app.include_router(sources.router, prefix="/sources", tags=["Sources"])
app.add_middleware(BodyLimitMiddleware)



@app.exception_handler(SQLAlchemyError)
@app.exception_handler(StorageError)
async def persistence_error(request, error):
    return JSONResponse(status_code=503, content={"detail": "Persistence unavailable; retry the operation."})


@app.exception_handler(LifecycleConflict)
async def lifecycle_conflict(request, error):
    return JSONResponse(status_code=409, content={"detail": str(error)})
