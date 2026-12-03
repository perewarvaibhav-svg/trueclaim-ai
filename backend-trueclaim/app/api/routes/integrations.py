"""E-commerce Integration Layer routes (OAuth, connections, sync, webhooks, n8n contracts)."""

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.dependencies import ServiceContainer, get_container, get_organization_id
from app.db.models import PlatformType
from app.schemas.common import ErrorResponse
from app.schemas.integrations import (
    ConnectionListResponse,
    ConnectionStatusResponse,
    ConnectPlatformRequest,
    ConnectPlatformResponse,
    DisconnectConnectionResponse,
    IntegrationCatalogResponse,
    N8nContractsResponse,
    OAuthCallbackResponse,
    SyncTriggerRequest,
    SyncTriggerResponse,
    WebhookIngestResponse,
)


router = APIRouter(prefix="/integrations", tags=["Integrations"])


@router.get(
    "",
    response_model=IntegrationCatalogResponse,
    summary="List supported e-commerce platform adapters and their capabilities",
)
def list_integrations(
    container: ServiceContainer = Depends(get_container),
) -> IntegrationCatalogResponse:
    return container.integration_service.list_platforms()


@router.get(
    "/connections",
    response_model=ConnectionListResponse,
    responses={422: {"model": ErrorResponse}},
    summary="List connected e-commerce stores for the requesting organization",
)
def list_connections(
    organization_id: str = Depends(get_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> ConnectionListResponse:
    return container.integration_service.list_connections(organization_id)


@router.delete(
    "/connections/{connection_id}",
    response_model=DisconnectConnectionResponse,
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Disconnect and purge an organization's platform connection",
)
def delete_connection(
    connection_id: str,
    organization_id: str = Depends(get_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> DisconnectConnectionResponse:
    return container.integration_service.delete_connection(connection_id, organization_id)


@router.get(
    "/n8n/contracts",
    response_model=N8nContractsResponse,
    summary="Get machine-readable n8n integration contracts (sync, webhook, retry)",
)
def get_n8n_contracts(
    container: ServiceContainer = Depends(get_container),
) -> N8nContractsResponse:
    return container.integration_service.get_n8n_contracts()


@router.post(
    "/{platform}/connect",
    response_model=ConnectPlatformResponse,
    status_code=status.HTTP_201_CREATED,
    responses={400: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Initiate OAuth connection flow for Shopify, WooCommerce, or Amazon SP-API",
)
def connect_platform(
    platform: PlatformType,
    payload: ConnectPlatformRequest,
    organization_id: str = Depends(get_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> ConnectPlatformResponse:
    return container.integration_service.connect_platform(
        platform=platform,
        organization_id=organization_id,
        request=payload,
    )


@router.get(
    "/{platform}/callback",
    response_model=OAuthCallbackResponse,
    responses={400: {"model": ErrorResponse}},
    summary="Handle OAuth callback, exchange code, and store encrypted credentials",
)
def oauth_callback(
    platform: PlatformType,
    request: Request,
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
    container: ServiceContainer = Depends(get_container),
) -> OAuthCallbackResponse:
    query_params = {k: str(v) for k, v in request.query_params.items()}
    return container.integration_service.handle_oauth_callback(
        platform=platform,
        code=code,
        state=state,
        query_params=query_params,
    )


@router.post(
    "/{platform}/webhooks",
    response_model=WebhookIngestResponse,
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}},
    summary="Ingest verified platform webhooks with idempotency and duplicate protection",
)
async def ingest_webhook(
    platform: PlatformType,
    request: Request,
    run_ai_analysis: bool = Query(default=True),
    container: ServiceContainer = Depends(get_container),
) -> WebhookIngestResponse:
    raw_body = await request.body()
    headers = {k: v for k, v in request.headers.items()}
    return container.integration_service.ingest_webhook(
        platform=platform,
        raw_body=raw_body,
        headers=headers,
        run_ai_analysis=run_ai_analysis,
    )


@router.post(
    "/{connection_id}/sync",
    response_model=SyncTriggerResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
    summary="Trigger paginated return synchronization and normalization for a connection",
)
def trigger_sync(
    connection_id: str,
    payload: SyncTriggerRequest | None = None,
    organization_id: str = Depends(get_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> SyncTriggerResponse:
    return container.integration_service.trigger_sync(
        connection_id=connection_id,
        organization_id=organization_id,
        request=payload or SyncTriggerRequest(),
    )


@router.get(
    "/{connection_id}/status",
    response_model=ConnectionStatusResponse,
    responses={404: {"model": ErrorResponse}},
    summary="Get connection health, capabilities, and recent sync job statuses",
)
def get_connection_status(
    connection_id: str,
    organization_id: str = Depends(get_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> ConnectionStatusResponse:
    return container.integration_service.get_connection_status(
        connection_id=connection_id,
        organization_id=organization_id,
    )
