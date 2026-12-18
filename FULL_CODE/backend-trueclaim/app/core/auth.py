"""Verified JWT authentication and organization-level access control."""

from dataclasses import dataclass
import hmac
from typing import Any

import jwt

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, AuthorizationError, DataValidationError


@dataclass(frozen=True)
class AuthContext:
    """Verified caller identity and organization scope."""

    user_id: str
    organization_id: str
    role: str = "reviewer"
    email: str | None = None
    auth_method: str = "header_dev"


def extract_organization_from_claims(claims: dict[str, Any]) -> str | None:
    """Extract organization_id from top-level or Supabase app/user metadata claims."""
    direct = claims.get("organization_id") or claims.get("org_id")
    if direct:
        return str(direct).strip()
    app_meta = claims.get("app_metadata")
    if isinstance(app_meta, dict) and (app_meta.get("organization_id") or app_meta.get("org_id")):
        return str(app_meta.get("organization_id") or app_meta.get("org_id")).strip()
    user_meta = claims.get("user_metadata")
    if isinstance(user_meta, dict) and (user_meta.get("organization_id") or user_meta.get("org_id")):
        return str(user_meta.get("organization_id") or user_meta.get("org_id")).strip()
    return None


def verify_supabase_jwt(token: str, settings: Settings) -> dict[str, Any]:
    """Verify a Supabase/HS256 JWT token using configured secret."""
    if not settings.supabase_jwt_secret:
        raise AuthenticationError(
            "JWT verification requested but RETURNIQ_SUPABASE_JWT_SECRET is not configured."
        )
    try:
        options = {"verify_aud": bool(settings.supabase_jwt_audience)}
        decoded = jwt.decode(
            token,
            settings.supabase_jwt_secret,
            algorithms=["HS256"],
            audience=settings.supabase_jwt_audience if settings.supabase_jwt_audience else None,
            options=options,
        )
        return dict(decoded)
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"Invalid or expired authentication token: {exc}") from exc


def resolve_auth_context(
    settings: Settings,
    authorization: str | None,
    x_organization_id: str | None,
    x_actor_id: str | None = None,
) -> AuthContext:
    """Resolve and enforce organization-level access control.

    - If Authorization Bearer token is provided (or require_verified_auth=True),
      verifies the JWT and enforces that X-Organization-ID (if supplied) matches
      the token's organization_id claim.
    - In local dev/test mode without require_verified_auth and without Bearer token,
      falls back to X-Organization-ID header so local integration tests stay seamless.
    """
    bearer_token: str | None = None
    if authorization:
        parts = authorization.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AuthenticationError("Malformed Authorization header; expected 'Bearer <token>'.")
        bearer_token = parts[1].strip()

    if settings.require_verified_auth and not bearer_token:
        raise AuthenticationError("Missing Bearer token for authenticated endpoint.")

    if bearer_token is not None:
        claims = verify_supabase_jwt(bearer_token, settings)
        token_org = extract_organization_from_claims(claims)
        if not token_org:
            raise AuthorizationError(
                "Authenticated token does not contain an organization_id claim."
            )
        if x_organization_id and x_organization_id.strip() != token_org:
            raise AuthorizationError(
                "X-Organization-ID header does not match authenticated token organization scope."
            )
        return AuthContext(
            user_id=str(claims.get("sub", x_actor_id or "authenticated_user")),
            organization_id=token_org,
            role=str(claims.get("role", "authenticated")),
            email=claims.get("email"),
            auth_method="supabase_jwt",
        )

    # Local dev / header-scoped fallback when require_verified_auth is False
    if not x_organization_id or not x_organization_id.strip():
        raise DataValidationError(
            "Missing required 'X-Organization-ID' header for organization isolation."
        )
    return AuthContext(
        user_id=(x_actor_id.strip() if x_actor_id and x_actor_id.strip() else "dev_operator"),
        organization_id=x_organization_id.strip(),
        role="operator",
        auth_method="header_dev",
    )


def resolve_escalation_auth_context(
    settings: Settings,
    authorization: str | None,
    x_organization_id: str | None,
    x_actor_id: str | None = None,
    x_n8n_secret: str | None = None,
) -> AuthContext:
    """Resolve auth context for Stage-2 n8n escalation routes.

    - Enforces `settings.n8n_integration_enabled`.
    - Accepts constant-time verified `X-ReturnIQ-N8N-Secret` (plus `X-Organization-ID`)
      when `settings.n8n_webhook_shared_secret` is configured, allowing secure n8n service-to-service
      calls even when `require_verified_auth=True`.
    - Otherwise delegates strictly to `resolve_auth_context`.
    """
    if not settings.n8n_integration_enabled:
        raise AuthorizationError("n8n escalation integration is disabled in configuration.")

    if x_n8n_secret is not None and x_n8n_secret.strip():
        expected = (settings.n8n_webhook_shared_secret or "").strip()
        if not expected or not hmac.compare_digest(x_n8n_secret.strip(), expected):
            raise AuthenticationError("Invalid n8n service shared secret.")
        if not x_organization_id or not x_organization_id.strip():
            raise DataValidationError(
                "Missing required 'X-Organization-ID' header for n8n service request."
            )
        return AuthContext(
            user_id=(
                x_actor_id.strip() if x_actor_id and x_actor_id.strip() else "n8n_stage2_service"
            ),
            organization_id=x_organization_id.strip(),
            role="n8n_service",
            auth_method="n8n_shared_secret",
        )

    return resolve_auth_context(
        settings=settings,
        authorization=authorization,
        x_organization_id=x_organization_id,
        x_actor_id=x_actor_id,
    )
