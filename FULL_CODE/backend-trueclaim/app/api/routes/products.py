"""Product-level return insights endpoint."""

from fastapi import APIRouter, Depends

from app.api.dependencies import ServiceContainer, get_container
from app.schemas.api import ProductInsightsResponse


router = APIRouter(prefix="/products", tags=["Products"])


@router.get(
    "/{product_id}/insights",
    response_model=ProductInsightsResponse,
    summary="Get product-level return insights aggregated from analyzed return records",
)
def get_product_insights(
    product_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ProductInsightsResponse:
    return container.product_service.get_insights(product_id)
