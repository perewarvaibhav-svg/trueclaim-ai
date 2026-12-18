"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.routes.counterfactuals import router as counterfactuals_router
from app.api.routes.decisions import router as decisions_router
from app.api.routes.dossiers import router as dossiers_router
from app.api.routes.escalations import router as escalations_router
from app.api.routes.evidence import router as evidence_router
from app.api.routes.explanations import router as explanations_router
from app.api.routes.health import router as health_router
from app.api.routes.integrations import router as integrations_router
from app.api.routes.investigations import router as investigations_router
from app.api.routes.model import router as model_router
from app.api.routes.predictions import router as predictions_router
from app.api.routes.products import router as products_router
from app.api.routes.r2_workspace import router as r2_workspace_router


api_v1_router = APIRouter()
api_v1_router.include_router(model_router)
api_v1_router.include_router(predictions_router)
api_v1_router.include_router(decisions_router)
api_v1_router.include_router(explanations_router)
api_v1_router.include_router(products_router)
api_v1_router.include_router(integrations_router)
api_v1_router.include_router(investigations_router)
api_v1_router.include_router(evidence_router)
api_v1_router.include_router(dossiers_router)
api_v1_router.include_router(counterfactuals_router)
api_v1_router.include_router(escalations_router)
api_v1_router.include_router(r2_workspace_router)

__all__ = ["api_v1_router", "health_router"]
