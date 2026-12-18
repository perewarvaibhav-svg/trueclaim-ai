"""API routes for n8n-exported JSON workflow import and Stage-2 Escalate Automation AI Agent."""

from email.parser import BytesParser
from email.policy import default as email_default_policy
import json
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request, status

from app.api.dependencies import ServiceContainer, get_container, get_escalation_auth_context
from app.core.auth import AuthContext
from app.core.exceptions import DataValidationError
from app.schemas.common import ErrorResponse
from app.schemas.escalations import (
    EscalationAutomateRequest,
    EscalationAutomationListResponse,
    EscalationAutomationPublic,
    N8nWorkflowDetailPublic,
    N8nWorkflowExecutionResponse,
    N8nWorkflowListResponse,
    N8nWorkflowPublic,
)


router = APIRouter(prefix="/escalations", tags=["Escalations & n8n Agent"])


def _extract_uploaded_json_bytes(raw_body: bytes, content_type: str) -> bytes:
    """Support both direct JSON bodies and multipart/form-data file uploads without extra deps."""
    if "multipart/form-data" in content_type.lower():
        header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
        if msg.is_multipart():
            for part in msg.iter_parts():
                payload = part.get_payload(decode=True)
                if payload is not None:
                    filename = part.get_filename() or ""
                    part_ct = (part.get_content_type() or "").lower()
                    if filename.endswith(".json") or "json" in part_ct or payload.lstrip().startswith((b"{", b"[")):
                        return payload
        raise DataValidationError(
            "Uploaded multipart payload did not contain a valid n8n .json workflow file."
        )
    return raw_body


@router.post(
    "/n8n/import",
    response_model=N8nWorkflowPublic,
    status_code=status.HTTP_201_CREATED,
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Import & parse an n8n-exported .json workflow definition for Escalate Automation",
)
def import_n8n_workflow(
    raw_workflow: dict[str, Any] | list[dict[str, Any]] = Body(
        ...,
        description="Raw JSON exported directly from n8n (object with nodes/connections/pinData or single-item array).",
    ),
    auth: AuthContext = Depends(get_escalation_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> N8nWorkflowPublic:
    return container.escalation_service.import_n8n_workflow(
        organization_id=auth.organization_id,
        actor_id=auth.user_id,
        raw_json=raw_workflow,
    )


@router.post(
    "/n8n/upload",
    response_model=N8nWorkflowExecutionResponse,
    status_code=status.HTTP_201_CREATED,
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Upload an n8n-exported .json file (raw JSON or multipart form file) and optionally run Stage-2 on pinned returns",
)
async def upload_n8n_workflow_file(
    request: Request,
    run_pinned: bool = Query(default=True),
    return_id: str | None = Query(default=None),
    n8n_execution_id: str | None = Query(default=None),
    auth: AuthContext = Depends(get_escalation_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> N8nWorkflowExecutionResponse:
    raw_body = await request.body()
    content_type = request.headers.get("content-type", "")
    json_bytes = _extract_uploaded_json_bytes(raw_body, content_type)
    if not json_bytes.strip():
        raise DataValidationError("Empty n8n JSON file uploaded.")
    try:
        parsed_json = json.loads(json_bytes.decode("utf-8-sig"))
    except Exception as exc:
        raise DataValidationError(f"Failed to decode n8n workflow JSON: {exc}") from exc

    return container.escalation_service.import_and_execute_n8n_workflow(
        organization_id=auth.organization_id,
        actor_id=auth.user_id,
        raw_json=parsed_json,
        run_pinned=run_pinned,
        target_return_id=return_id,
        n8n_execution_id=n8n_execution_id,
    )


@router.get(
    "/n8n/workflows",
    response_model=N8nWorkflowListResponse,
    summary="List imported n8n-exported Escalate Automation workflows for the organization",
)
def list_n8n_workflows(
    auth: AuthContext = Depends(get_escalation_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> N8nWorkflowListResponse:
    return container.escalation_service.list_workflows(organization_id=auth.organization_id)


@router.get(
    "/n8n/workflows/{workflow_id}",
    response_model=N8nWorkflowDetailPublic,
    responses={404: {"model": ErrorResponse}},
    summary="Get parsed details and stored n8n-exported JSON for an imported workflow",
)
def get_n8n_workflow(
    workflow_id: str,
    auth: AuthContext = Depends(get_escalation_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> N8nWorkflowDetailPublic:
    return container.escalation_service.get_workflow(
        workflow_id=workflow_id,
        organization_id=auth.organization_id,
    )


@router.post(
    "/automate",
    response_model=EscalationAutomationPublic,
    status_code=status.HTTP_201_CREATED,
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
    summary="Run Stage-2 Escalate Automation AI Agent to check escalation drivers and decide reject vs accept",
)
def run_escalation_automation(
    payload: EscalationAutomateRequest,
    auth: AuthContext = Depends(get_escalation_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> EscalationAutomationPublic:
    return container.escalation_service.automate_escalation(
        organization_id=auth.organization_id,
        actor_id=auth.user_id,
        request=payload,
    )


@router.get(
    "",
    response_model=EscalationAutomationListResponse,
    summary="List Stage-2 Escalate Automation verdicts for the organization",
)
def list_escalation_automations(
    return_id: str | None = Query(default=None),
    auth: AuthContext = Depends(get_escalation_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> EscalationAutomationListResponse:
    return container.escalation_service.list_escalations(
        organization_id=auth.organization_id,
        return_id=return_id,
    )


@router.get(
    "/{escalation_id}",
    response_model=EscalationAutomationPublic,
    responses={404: {"model": ErrorResponse}},
    summary="Get a Stage-2 Escalate Automation verdict and thorough check breakdown by ID",
)
def get_escalation_automation(
    escalation_id: str,
    auth: AuthContext = Depends(get_escalation_auth_context),
    container: ServiceContainer = Depends(get_container),
) -> EscalationAutomationPublic:
    return container.escalation_service.get_escalation(
        escalation_id=escalation_id,
        organization_id=auth.organization_id,
    )
