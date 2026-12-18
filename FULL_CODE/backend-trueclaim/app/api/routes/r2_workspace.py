"""R2 Workspace API routes powering ReturnIQ frontend dashboards & interactive workflows."""

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import ServiceContainer, get_container, get_optional_organization_id


router = APIRouter(prefix="/workspace", tags=["Workspace"])


class CopilotQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: str = Field(..., min_length=1, max_length=2000)
    model: str | None = Field(default=None, min_length=1, max_length=128)


@router.get("/overview", summary="Live R2 dataset overview, trends, distributions, and model metrics")
def workspace_overview(
    organization_id: str | None = Depends(get_optional_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.get_overview(organization_id=organization_id)


@router.get("/cases", summary="Search and filter scored R2 return cases")
def workspace_cases(
    search: str = Query(default=""),
    decision: str = Query(default="all"),
    category: str = Query(default="all"),
    predicted_class: str = Query(default="all"),
    limit: int = Query(default=40, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.list_cases(
        search=search,
        decision=decision,
        category=category,
        predicted_class=predicted_class,
        limit=limit,
        offset=offset,
    )


@router.get("/cases/{return_id}", summary="Get case details with live SHAP TreeExplainer attributions")
def workspace_case_detail(
    return_id: str,
    organization_id: str | None = Depends(get_optional_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.get_case_detail(
        return_id=return_id,
        organization_id=organization_id or "default_org",
    )


@router.get("/analytics", summary="Time-series & category analytics from R2 returns")
def workspace_analytics(
    date_range: str = Query(default="all"),
    interval: str = Query(default="monthly"),
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.get_analytics(date_range=date_range, interval=interval)


@router.get("/export/predictions", summary="Download R2 scored predictions CSV")
def export_predictions_csv(
    container: ServiceContainer = Depends(get_container),
) -> PlainTextResponse:
    sub_file = container.settings.r2_submission_dir / "R2_predictions.csv"
    if sub_file.exists():
        content = sub_file.read_text(encoding="utf-8")
    else:
        content = "return_id,decision,confidence,justification\n"
    return PlainTextResponse(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=R2_predictions.csv"},
    )


@router.get("/products", summary="Product intelligence, fit signals, and top-5 size chart recommendations")
def workspace_products(
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.get_products_overview()


@router.get("/customers", summary="List sample customers with multi-return histories")
def workspace_customers_sample(
    limit: int = Query(default=12, ge=1, le=50),
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return {"customers": container.r2_workspace_service.list_sample_customers(limit=limit)}


@router.get("/customers/{customer_id}", summary="Lookup privacy-conscious customer profile and timeline")
def workspace_customer_detail(
    customer_id: str,
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.get_customer_profile(customer_id)


@router.get("/audit-trail", summary="Organization decision & investigation audit trail")
def workspace_audit_trail(
    organization_id: str | None = Depends(get_optional_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.get_audit_trail(
        organization_id=organization_id or "default_org"
    )


@router.post("/copilot", summary="Grounded ReturnIQ Copilot Q&A over live R2 cases, SHAP & products")
def workspace_copilot(
    payload: CopilotQueryRequest,
    organization_id: str | None = Depends(get_optional_organization_id),
    container: ServiceContainer = Depends(get_container),
) -> dict:
    return container.r2_workspace_service.ask_copilot(
        question=payload.question,
        organization_id=organization_id or "default_org",
        model=payload.model,
    )
