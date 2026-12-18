"""Automated Return Investigation Agent API routes."""

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import ServiceContainer, get_auth_context, get_container
from app.core.auth import AuthContext
from app.schemas.common import ErrorResponse
from app.schemas.expansion import (
    InvestigationCreateRequest,
    InvestigationListResponse,
    InvestigationPublic,
    InvestigationReviewUpdateRequest,
)


router = APIRouter(prefix="/investigations", tags=["Investigations"])


@router.post(
    "",
    response_model=InvestigationPublic,
    status_code=status.HTTP_201_CREATED,
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
    summary="Launch an Automated Return Investigation Agent workflow and generate a report",
)
def create_investigation(
    payload: InvestigationCreateRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> InvestigationPublic:
    return container.investigation_service.create_and_run(
        organization_id=auth.organization_id,
        actor_id=auth.user_id,
        request=payload,
    )


@router.get(
    "",
    response_model=InvestigationListResponse,
    summary="List return investigations for the organization",
)
def list_investigations(
    return_id: str | None = Query(default=None),
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> InvestigationListResponse:
    return container.investigation_service.list_investigations(
        organization_id=auth.organization_id,
        return_id=return_id,
    )


@router.get(
    "/{investigation_id}",
    response_model=InvestigationPublic,
    responses={404: {"model": ErrorResponse}},
    summary="Get an investigation, its tool trace, and latest structured report",
)
def get_investigation(
    investigation_id: str,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> InvestigationPublic:
    return container.investigation_service.get_investigation(
        investigation_id=investigation_id,
        organization_id=auth.organization_id,
    )


@router.patch(
    "/{investigation_id}/review",
    response_model=InvestigationPublic,
    responses={404: {"model": ErrorResponse}},
    summary="Record a human reviewer's decision or escalation update on an investigation",
)
def update_investigation_review(
    investigation_id: str,
    payload: InvestigationReviewUpdateRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> InvestigationPublic:
    return container.investigation_service.update_human_review(
        investigation_id=investigation_id,
        organization_id=auth.organization_id,
        request=payload,
    )
