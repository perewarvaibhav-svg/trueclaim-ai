"""Health check route (GET /health)."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from app.api.dependencies import ServiceContainer, get_container
from app.core.constants import NLPStatus
from app.core.logging import request_id_ctx
from app.schemas.api import HealthResponse


router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health and model readiness check",
)
def get_health(container: ServiceContainer = Depends(get_container)) -> HealthResponse:
    settings = container.settings
    nlp_status = (
        NLPStatus.LOADED
        if container.nlp_analyzer.status == NLPStatus.MODEL_NOT_LOADED
        and container.feature_engineer.has_nlp_artifacts
        else container.nlp_analyzer.status
    )
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        runtime_mode=settings.runtime_mode,
        model_status=container.classifier.status,
        nlp_status=nlp_status,
        cost_matrix_loaded=container.decision_engine.cost_matrix_loaded,
        persistence_backend=container.repository.backend_name,
        supabase_configured=settings.supabase_configured,
        timestamp=datetime.now(timezone.utc),
        request_id=request_id_ctx.get(),
    )
