"""Platform adapter registry and exports."""

from app.core.config import Settings
from app.core.exceptions import IntegrationNotFoundError
from app.db.models import PlatformType
from app.integrations.adapters.amazon_sp_api import AmazonSPAPIAdapter
from app.integrations.adapters.shopify import ShopifyAdapter
from app.integrations.adapters.woocommerce import WooCommerceAdapter
from app.integrations.base import BasePlatformAdapter


class PlatformAdapterRegistry:
    """Factory and registry for modular e-commerce platform adapters."""

    def __init__(self, settings: Settings) -> None:
        self._adapters: dict[PlatformType, BasePlatformAdapter] = {
            PlatformType.SHOPIFY: ShopifyAdapter(settings),
            PlatformType.WOOCOMMERCE: WooCommerceAdapter(settings),
            PlatformType.AMAZON_SP_API: AmazonSPAPIAdapter(settings),
        }

    def get(self, platform: PlatformType) -> BasePlatformAdapter:
        adapter = self._adapters.get(platform)
        if adapter is None:
            raise IntegrationNotFoundError(
                f"Unsupported e-commerce platform '{platform}'."
            )
        return adapter

    def list_adapters(self) -> list[BasePlatformAdapter]:
        return list(self._adapters.values())
