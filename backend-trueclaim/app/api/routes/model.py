"""Model metadata & readiness endpoint (GET /api/v1/model/info)."""

from fastapi import APIRouter, Depends

from app.api.dependencies import ServiceContainer, get_container
from app.core.constants import RETURN_CLASSES
from app.core.logging import request_id_ctx
from app.schemas.api import ModelInfoResponse


router = APIRouter(prefix="/model", tags=["Model"])


@router.get(
    "/info",
    response_model=ModelInfoResponse,
    summary="Get ML/NLP model metadata, artifact status, and verified metrics",
)
def get_model_info(container: ServiceContainer = Depends(get_container)) -> ModelInfoResponse:
    classifier = container.classifier
    settings = container.settings
    notes = (
        "Trained CatBoost model artifact is loaded."
        if classifier.is_trained
        else (
            "No trained CatBoost model artifact is present. "
            + (
                "Running in mock_development mode for API integration testing."
                if settings.is_mock_mode
                else "Returning explicit model_not_trained status; predictions will not be fabricated."
            )
        )
    )
    return ModelInfoResponse(
        model_version=classifier.model_version,
        model_status=classifier.status,
        runtime_mode=settings.runtime_mode,
        is_trained=classifier.is_trained,
        artifact_path=str(settings.catboost_model_path),
        artifact_exists=settings.catboost_model_path.exists(),
        classes=list(RETURN_CLASSES),
        feature_names=classifier.feature_names,
        calibration_method=container.calibrator.calibration_method,
        calibrator_exists=container.calibrator.calibrator_exists,
        nlp_model_name=settings.nlp_model_name,
        nlp_status=container.nlp_analyzer.status,
        decision_engine_version=settings.decision_engine_version,
        cost_matrix_version=container.decision_engine.cost_matrix_version,
        evaluation_metrics=classifier.evaluation_metrics,
        trained_at=classifier.trained_at,
        notes=notes,
        request_id=request_id_ctx.get(),
    )
