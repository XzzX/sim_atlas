from fastapi import APIRouter

from sim_atlas.server.api.ai import router as ai_router
from sim_atlas.server.api.execution_results import router as execution_results_router
from sim_atlas.server.api.meta import router as meta_router
from sim_atlas.server.api.nodes import router as nodes_router
from sim_atlas.server.api.search import router as search_router

api_router = APIRouter(prefix="/api/v1")
for _router in (
    nodes_router,
    execution_results_router,
    search_router,
    meta_router,
    ai_router,
):
    api_router.include_router(_router)

__all__ = ["api_router"]
