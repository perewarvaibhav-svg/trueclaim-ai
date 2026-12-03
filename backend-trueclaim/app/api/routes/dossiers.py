"""Dispute Dossier API routes."""

from fastapi import APIRouter, Depends, status

from app.api.dependencies import ServiceContainer, get_auth_context, get_container
from app.core.auth import AuthContext
from app.schemas.common import ErrorResponse
from app.schemas.expansion import DisputeDossierPublic, DossierGenerateRequest


router = APIRouter(prefix="/dossiers", tags=["Dossiers"])


@router.post(
    "/generate",
    response_model=DisputeDossierPublic,
    status_code=status.HTTP_201_CREATED,
    responses={404: {"model": ErrorResponse}},
    summary="Compile a structured, checksummed dispute dossier for a return request",
)
def generate_dispute_dossier(
    payload: DossierGenerateRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> DisputeDossierPublic:
    return container.dossier_service.generate_dossier(
        organization_id=auth.organization_id,
        actor_id=auth.user_id,
        request=payload,
    )


@router.get(
    "/{dossier_id}",
    response_model=DisputeDossierPublic,
    responses={404: {"model": ErrorResponse}},
    summary="Retrieve a generated dispute dossier by ID",
)
def get_dispute_dossier(
    dossier_id: str,
    auth: AuthContext = Depends(get_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> DisputeDossierPublic:
    return container.dossier_service.get_dossier(
        dossier_id=dossier_id,
        organization_id=auth.organization_id,
    )
