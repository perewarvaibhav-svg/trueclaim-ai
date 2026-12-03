"""FastAPI application factory and entrypoint for TrueClaim."""

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.api.dependencies import get_container
from app.api.middleware import configure_middleware
from app.api.routes import api_v1_router, health_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize core service container on startup and log lifecycle events."""
    logger = get_logger(__name__)
    container = get_container()
    logger.info(
        "TrueClaim backend started (mode=%s, model_status=%s, nlp_status=%s, persistence=%s)",
        container.settings.runtime_mode.value,
        container.classifier.status.value,
        container.nlp_analyzer.status.value,
        container.repository.backend_name,
    )
    yield
    logger.info("TrueClaim backend shutting down.")


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure the TrueClaim FastAPI application."""
    settings = settings_override or get_settings()
    configure_logging(level=settings.log_level, use_json=settings.log_json)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "TrueClaim Core AI Backend & Modular E-commerce Integration Layer. "
            "Predictions are probabilistic risk indicators preserving human review."
        ),
        lifespan=lifespan,
    )

    configure_middleware(app, settings)
    register_exception_handlers(app)

    app.include_router(health_router)
    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
