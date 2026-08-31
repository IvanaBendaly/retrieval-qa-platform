from fastapi import FastAPI

from app.api.routes import repositories, workspaces

app = FastAPI(
    title="Production Knowledge System",
    version="0.1.0",
)

app.include_router(workspaces.router, prefix="/workspaces", tags=["Workspaces"])
app.include_router(repositories.router, prefix="/repositories", tags=["Repositories"])
