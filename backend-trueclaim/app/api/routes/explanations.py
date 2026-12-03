"""SHAP explainability endpoint."""

from fastapi import APIRouter, Depends

from app.api.dependencies import ServiceContainer, get_container
from app.schemas.api import ExplanationGenerateRequest, ExplanationGenerateResponse
from app.schemas.common import ErrorResponse


router = APIRouter(prefix="/explanations", tags=["Explanations"])


@router.post(
    "/generate",
    response_model=ExplanationGenerateResponse,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Generate SHAP explanations for a payload or stored prediction_id",
)
def generate_explanation(
    payload: ExplanationGenerateRequest,
    container: ServiceContainer = Depends(get_container),
) -> ExplanationGenerateResponse:
    return container.explanation_service.generate(payload)
