"""Prediction analysis endpoints."""

from fastapi import APIRouter, Depends, status

from app.api.dependencies import (
    ServiceContainer,
    get_container,
    get_optional_organization_id,
)
from app.schemas.common import ErrorResponse
from app.schemas.prediction import (
    BatchPredictionRequest,
    BatchPredictionResponse,
    PredictionAnalyzeRequest,
    PredictionAnalyzeResponse,
)


router = APIRouter(prefix="/predictions", tags=["Predictions"])


@router.post(
    "/analyze",
    response_model=PredictionAnalyzeResponse,
    status_code=status.HTTP_200_OK,
    responses={
        422: {"model": ErrorResponse, "description": "Validation error"},
        500: {"model": ErrorResponse, "description": "Internal error"},
    },
    summary="Analyze a single e-commerce return request through the full ReturnIQ AI pipeline",
)
def analyze_prediction(
    payload: PredictionAnalyzeRequest,
    organization_id: str | None = Depends(get_optional_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> PredictionAnalyzeResponse:
    return container.prediction_service.analyze(payload, organization_id=organization_id)


@router.post(
    "/batch",
    response_model=BatchPredictionResponse,
    status_code=status.HTTP_200_OK,
    responses={422: {"model": ErrorResponse}},
    summary="Analyze a batch of e-commerce return requests",
)
def analyze_batch_predictions(
    payload: BatchPredictionRequest,
    organization_id: str | None = Depends(get_optional_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> BatchPredictionResponse:
    return container.prediction_service.analyze_batch(payload, organization_id=organization_id)


@router.get(
    "/{prediction_id}",
    response_model=PredictionAnalyzeResponse,
    responses={404: {"model": ErrorResponse, "description": "Prediction not found"}},
    summary="Retrieve a previously analyzed prediction by ID",
)
def get_prediction_by_id(
    prediction_id: str,
    organization_id: str | None = Depends(get_optional_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> PredictionAnalyzeResponse:
    return container.prediction_service.get_prediction(
        prediction_id, organization_id=organization_id
    )
