"""Decision engine evaluation endpoint."""

from fastapi import APIRouter, Depends

from app.api.dependencies import ServiceContainer, get_container
from app.schemas.api import DecisionEvaluateRequest, DecisionEvaluateResponse
from app.schemas.common import ErrorResponse


router = APIRouter(prefix="/decisions", tags=["Decisions"])


@router.post(
    "/evaluate",
    response_model=DecisionEvaluateResponse,
    responses={422: {"model": ErrorResponse}},
    summary="Evaluate expected-cost minimisation over class probabilities",
)
def evaluate_decision(
    payload: DecisionEvaluateRequest,
    container: ServiceContainer = Depends(get_container),
) -> DecisionEvaluateResponse:
    return container.decision_service.evaluate(payload)
