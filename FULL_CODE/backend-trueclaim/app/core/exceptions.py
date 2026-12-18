"""Custom domain exceptions and FastAPI exception handlers."""

from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.logging import get_logger, request_id_ctx


logger = get_logger(__name__)


class ReturnIQError(Exception):
    """Base exception for ReturnIQ domain errors."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class DataValidationError(ReturnIQError):
    """Raised when input domain data fails validation rules."""

    status_code = 422
    error_code = "DATA_VALIDATION_ERROR"


class ConfigurationError(ReturnIQError):
    """Raised when required configuration (e.g., cost matrix) is missing or invalid."""

    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code = "CONFIGURATION_ERROR"


class ModelNotTrainedError(ReturnIQError):
    """Raised when an operation strictly requires trained model artifacts that do not exist."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "MODEL_NOT_TRAINED"


class PredictionNotFoundError(ReturnIQError):
    """Raised when a prediction_id is not found in the persistence store."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "PREDICTION_NOT_FOUND"


class PersistenceError(ReturnIQError):
    """Raised when reading/writing to the persistence backend fails."""

    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "PERSISTENCE_ERROR"


class IntegrationError(ReturnIQError):
    """Raised when an e-commerce platform integration operation fails."""

    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "INTEGRATION_ERROR"


class IntegrationNotFoundError(ReturnIQError):
    """Raised when an integration connection or platform is not found for the organization."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "INTEGRATION_NOT_FOUND"


class WebhookVerificationError(ReturnIQError):
    """Raised when an incoming platform webhook signature is invalid or missing."""

    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "WEBHOOK_SIGNATURE_INVALID"


class PlatformRateLimitError(ReturnIQError):
    """Raised when an upstream platform API rate limit persists past retries."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "PLATFORM_RATE_LIMITED"


class AuthenticationError(ReturnIQError):
    """Raised when bearer token authentication is missing or invalid."""

    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "AUTHENTICATION_REQUIRED"


class AuthorizationError(ReturnIQError):
    """Raised when caller lacks access to the requested organization or resource."""

    status_code = status.HTTP_403_FORBIDDEN
    error_code = "ORGANIZATION_ACCESS_DENIED"


class ResourceNotFoundError(ReturnIQError):
    """Raised when an investigation, evidence, dossier, or review resource is not found."""

    status_code = status.HTTP_404_NOT_FOUND
    error_code = "RESOURCE_NOT_FOUND"


TrueClaimError = ReturnIQError


def _error_payload(
    error_code: str,
    message: str,
    details: Any = None,
) -> dict[str, Any]:
    return {
        "error": {
            "code": error_code,
            "message": message,
            "details": details,
            "request_id": request_id_ctx.get(),
        }
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Attach consistent structured error handlers to the FastAPI app."""

    @app.exception_handler(ReturnIQError)
    async def handle_returniq_error(_: Request, exc: ReturnIQError) -> JSONResponse:
        logger.warning(
            "Domain error: %s (%s)",
            exc.message,
            exc.error_code,
            extra={"error_code": exc.error_code, "details": exc.details},
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.error_code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        safe_errors = jsonable_encoder(
            exc.errors(),
            custom_encoder={Exception: lambda e: str(e)},
        )
        logger.info("Request validation failed", extra={"errors": safe_errors})
        return JSONResponse(
            status_code=422,
            content=_error_payload(
                "REQUEST_VALIDATION_ERROR",
                "Request payload failed validation.",
                safe_errors,
            ),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload("HTTP_ERROR", str(exc.detail)),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_error_payload(
                "INTERNAL_SERVER_ERROR",
                "An unexpected internal error occurred.",
            ),
        )
