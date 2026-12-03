"""Fairness & False-Positive Intelligence API routes."""

from fastapi import APIRouter, Depends, status

from app.api.dependencies import ServiceContainer, get_auth_context, get_container
from app.core.auth import AuthContext
from app.schemas.common import ErrorResponse
from app.schemas.expansion import (
    FairnessOutcomeCreateRequest,
    FairnessOutcomePublic,
    FairnessReportResponse,
)


router = APIRouter(prefix="/fairness", tags=["Fairness"])


@router.post(
    "/outcomes",
    response_model=FairnessOutcomePublic,
    status_code=status.HTTP_201_CREATED,
    responses={404: {"model": ErrorResponse}},
    summary="Record a verified human-review outcome for false-positive and fairness monitoring",
)
def record_fairness_outcome(
    payload: FairnessOutcomeCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> FairnessOutcomePublic:
    return container.fairness_service.record_outcome(
        organization_id=auth.organization_id,
        request=payload,
    )


@router.get(
    "/report",
    response_model=FairnessReportResponse,
    summary="Get false-positive rate, genuine misflag list, and segmented fairness report",
)
def get_fairness_report(
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> FairnessReportResponse:
    return container.fairness_service.get_report(organization_id=auth.organization_id)
