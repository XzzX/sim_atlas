from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware

from sim_atlas.domain.exceptions import AINotConfiguredError
from sim_atlas.server.api import api_router
from sim_atlas.server.dependencies import set_storage
from sim_atlas.server.mcp import mcp_app
from sim_atlas.server.settings import load_settings
from sim_atlas.server.static_files import mount_spas
from sim_atlas.storage.storage_interface import create_storage


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    storage = create_storage(settings.config_dir, settings.embedding_config())
    set_storage(storage)
    try:
        async with mcp_app.lifespan(app):
            yield
    finally:
        set_storage(None)
        storage.close()


app = FastAPI(
    lifespan=lifespan,
    title="Simulation Atlas",
    description="One place to store all your simulation knowledge. Upload your functions, search for existing ones, and let AI enrich your documentation.",
    version=version("sim-atlas"),
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AINotConfiguredError)
async def ai_not_configured_handler(
    request: Request, exc: AINotConfiguredError
) -> Response:
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="AI features are not configured",
    )


app.include_router(api_router)

app.mount("/mcp", mcp_app)

mount_spas(app)
