"""Counterfactual Return Investigation API routes."""

from fastapi import APIRouter, Depends

from app.api.dependencies import ServiceContainer, get_auth_context, get_container
from app.core.auth import AuthContext
from app.schemas.common import ErrorResponse
from app.schemas.expansion import CounterfactualAnalyzeRequest, CounterfactualAnalyzeResponse


router = APIRouter(prefix="/counterfactuals", tags=["Counterfactuals"])


@router.post(
    "/analyze",
    response_model=CounterfactualAnalyzeResponse,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Evaluate hypothetical counterfactual changes against the TrueClaim AI & decision pipeline",
)
def analyze_counterfactuals(
    payload: CounterfactualAnalyzeRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> CounterfactualAnalyzeResponse:
    return container.counterfactual_service.simulate(
        organization_id=auth.organization_id,
        request=payload,
    )
