"""Evidence Chain & Adaptive Evidence Collection API routes."""

from fastapi import APIRouter, Depends, status

from app.api.dependencies import ServiceContainer, get_auth_context, get_container
from app.core.auth import AuthContext
from app.schemas.common import ErrorResponse
from app.schemas.expansion import (
    AdaptiveEvidenceRequest,
    AdaptiveEvidenceResponse,
    EvidenceChainResponse,
    EvidenceInspectRequest,
    EvidenceRecordCreateRequest,
    EvidenceRecordPublic,
)


router = APIRouter(prefix="/evidence", tags=["Evidence"])


@router.post(
    "",
    response_model=EvidenceRecordPublic,
    status_code=status.HTTP_201_CREATED,
    summary="Record a timestamped evidence item in a return's chain of custody",
)
def add_evidence_record(
    payload: EvidenceRecordCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> EvidenceRecordPublic:
    return container.evidence_service.add_evidence(
        organization_id=auth.organization_id,
        actor_id=auth.user_id,
        request=payload,
    )


@router.post(
    "/recommendations",
    response_model=AdaptiveEvidenceResponse,
    summary="Compute adaptive evidence collection recommendations and optional workflow tasks",
)
def recommend_adaptive_evidence(
    payload: AdaptiveEvidenceRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> AdaptiveEvidenceResponse:
    return container.evidence_service.recommend_adaptive_evidence(
        organization_id=auth.organization_id,
        request=payload,
    )


@router.post(
    "/{evidence_id}/inspect",
    response_model=EvidenceRecordPublic,
    responses={404: {"model": ErrorResponse}},
    summary="Record warehouse or analyst inspection outcome for an evidence record",
)
def inspect_evidence_record(
    evidence_id: str,
    payload: EvidenceInspectRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> EvidenceRecordPublic:
    return container.evidence_service.inspect_evidence(
        evidence_id=evidence_id,
        organization_id=auth.organization_id,
        request=payload,
    )


@router.get(
    "/{return_id}",
    response_model=EvidenceChainResponse,
    summary="Retrieve chronological evidence chain and adaptive evidence requests for a return",
)
def get_evidence_chain(
    return_id: str,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> EvidenceChainResponse:
    return container.evidence_service.get_evidence_chain(
        return_id=return_id,
        organization_id=auth.organization_id,
    )
