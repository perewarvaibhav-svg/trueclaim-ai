"""Tests for verified JWT authentication and cross-organization isolation."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import jwt

from tests.conftest import _build_test_client
from app.core.constants import RuntimeMode


def _make_jwt(secret: str, org_id: str, sub: str = "user_01") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": sub,
        "aud": "authenticated",
        "role": "authenticated",
        "organization_id": org_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def test_verified_jwt_auth_and_org_mismatch_rejection(
    tmp_path: Path, sample_payload: dict[str, Any]
) -> None:
    secret = "super-secret-supabase-jwt-key-32bytes"
    client: TestClient = _build_test_client(
        tmp_path,
        RuntimeMode.MOCK_DEVELOPMENT,
        extra_settings={
            "supabase_jwt_secret": secret,
            "require_verified_auth": True,
        },
    )

    # 1. Missing Bearer token -> 401
    r_no_auth = client.get("/api/v1/investigations")
    assert r_no_auth.status_code == 401
    assert r_no_auth.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"

    # 2. Invalid JWT -> 401
    r_bad_jwt = client.get(
        "/api/v1/investigations",
        headers={"Authorization": "Bearer invalid.jwt.token"},
    )
    assert r_bad_jwt.status_code == 401

    # 3. Valid JWT for org_alpha with mismatched X-Organization-ID -> 403
    token_alpha = _make_jwt(secret, "org_alpha")
    r_mismatch = client.get(
        "/api/v1/investigations",
        headers={
            "Authorization": f"Bearer {token_alpha}",
            "X-Organization-ID": "org_beta",
        },
    )
    assert r_mismatch.status_code == 403
    assert r_mismatch.json()["error"]["code"] == "ORGANIZATION_ACCESS_DENIED"

    # 4. Valid JWT for org_alpha succeeds and isolates from org_beta
    r_create = client.post(
        "/api/v1/investigations",
        headers={"Authorization": f"Bearer {token_alpha}"},
        json={
            "return_id": sample_payload["return_request"]["return_id"],
            "payload": sample_payload,
            "trigger_reason": "jwt_auth_test",
        },
    )
    assert r_create.status_code == 201
    inv_id = r_create.json()["id"]

    token_beta = _make_jwt(secret, "org_beta", sub="user_02")
    r_cross_read = client.get(
        f"/api/v1/investigations/{inv_id}",
        headers={"Authorization": f"Bearer {token_beta}"},
    )
    assert r_cross_read.status_code == 404
