"""Shared Pytest fixtures and payload builders for ReturnIQ tests."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.api.dependencies import ServiceContainer
from app.core.config import BASE_DIR, Settings
from app.core.constants import RuntimeMode
from app.main import create_app


@pytest.fixture()
def sample_payload() -> dict[str, Any]:
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    return {
        "return_request": {
            "return_id": "ret_test_001",
            "reason_code": "defective",
            "reason_text": "The stitching tore and zipper broke on arrival.",
            "language": "en",
            "requested_at": now.isoformat(),
            "return_channel": "portal",
            "evidence_photos_count": 2,
            "claimed_condition": "defective",
            "refund_method": "original_payment",
            "requested_refund_amount": 89.99,
        },
        "customer": {
            "customer_id": "cust_test_001",
            "account_created_at": (now - timedelta(days=120)).isoformat(),
            "total_orders_count": 6,
            "total_returns_count": 1,
            "returns_last_30d": 1,
            "returns_last_90d": 1,
            "lifetime_spend": 540.0,
            "lifetime_refund_amount": 89.99,
            "verified_email": True,
            "prior_abusive_flags": 0,
            "chargeback_count": 0,
            "country_code": "US",
        },
        "order": {
            "order_id": "ord_test_001",
            "order_placed_at": (now - timedelta(days=10)).isoformat(),
            "delivered_at": (now - timedelta(days=5)).isoformat(),
            "total_amount": 89.99,
            "currency": "USD",
            "payment_method": "card",
            "discount_amount": 0.0,
            "is_first_order": False,
            "shipping_country": "US",
            "express_shipping": False,
        },
        "order_item": {
            "order_item_id": "item_test_001",
            "quantity_ordered": 1,
            "quantity_returned": 1,
            "unit_price": 89.99,
            "discount_applied": 0.0,
            "size_ordered": "L",
            "color_ordered": "Black",
            "is_final_sale": False,
            "was_gift": False,
        },
        "product": {
            "product_id": "prod_test_001",
            "sku": "SKU-TEST-001",
            "category": "apparel",
            "subcategory": "jackets",
            "brand": "TestBrand",
            "unit_cost": 35.0,
            "historical_return_rate": 0.08,
            "historical_defect_rate": 0.03,
            "historical_fit_issue_rate": 0.02,
            "is_high_value_item": False,
            "fragile": False,
        },
    }


def _build_test_client(
    tmp_path: Path,
    runtime_mode: RuntimeMode,
    extra_settings: dict[str, Any] | None = None,
) -> TestClient:
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    cost_matrix_dest = tmp_path / "cost_matrix.json"
    shutil.copy(BASE_DIR / "configs" / "cost_matrix.json", cost_matrix_dest)

    params: dict[str, Any] = {
        "runtime_mode": runtime_mode,
        "environment": "test",
        "log_json": False,
        "models_dir": models_dir,
        "cost_matrix_path": cost_matrix_dest,
        "nlp_local_files_only": True,
        "persistence_backend": "memory",
    }
    if extra_settings:
        params.update(extra_settings)

    settings = Settings(_env_file=None, **params)
    app = create_app(settings_override=settings)
    container = ServiceContainer(settings)

    from app.api.dependencies import get_container

    app.dependency_overrides[get_container] = lambda: container
    return TestClient(app)


@pytest.fixture()
def prod_untrained_client(tmp_path: Path) -> TestClient:
    """Client running in strict production mode with no model artifacts."""
    return _build_test_client(tmp_path, RuntimeMode.PRODUCTION)


@pytest.fixture()
def mock_client(tmp_path: Path) -> TestClient:
    """Client running in explicit mock_development mode for API integration testing."""
    return _build_test_client(
        tmp_path,
        RuntimeMode.MOCK_DEVELOPMENT,
        extra_settings={
            "shopify_webhook_secret": "test_shopify_secret",
            "woocommerce_webhook_secret": "test_woo_secret",
            "amazon_webhook_secret": "test_amazon_secret",
        },
    )
