"""Safe live external integration smoke tests for TrueClaim / ReturnIQ Stage-2 deployment.

Usage (from repository root d:\\TrueClaim-AI):
  .\\FULL_CODE\\backend-trueclaim\\.venv\\Scripts\\python.exe scripts\\smoke_test_external.py --check groq
  .\\FULL_CODE\\backend-trueclaim\\.venv\\Scripts\\python.exe scripts\\smoke_test_external.py --check supabase
  .\\FULL_CODE\\backend-trueclaim\\.venv\\Scripts\\python.exe scripts\\smoke_test_external.py --check migration003
  .\\FULL_CODE\\backend-trueclaim\\.venv\\Scripts\\python.exe scripts\\smoke_test_external.py --check n8n --org-id org_demo
  .\\FULL_CODE\\backend-trueclaim\\.venv\\Scripts\\python.exe scripts\\smoke_test_external.py --check all

Safety guarantees:
- Never prints or logs secret values (keys, JWT secrets, shared secrets, webhook tokens).
- Never triggers merchant refunds, chargebacks, or customer-facing decisions.
- n8n check uses synthetic 'RET-SMOKE-*' minimal context that safely routes to human_review_required
  with review_queue_persisted=false and merchant_action=not_executed_*.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import uuid

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "FULL_CODE" / "backend-trueclaim"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.escalation_agent import _safe_parse_llm_json  # noqa: E402
from app.agents.investigation_agent import ExternalLLMClient  # noqa: E402
from app.core.config import Settings  # noqa: E402


def _sanitize_error(exc: Exception) -> str:
    msg = f"{type(exc).__name__}: {str(exc)[:220]}"
    msg = re.sub(r"Bearer\s+[A-Za-z0-9._-]+", "Bearer [REDACTED]", msg, flags=re.IGNORECASE)
    msg = re.sub(r"(gsk_|sb_secret_)[A-Za-z0-9_-]+", r"\1[REDACTED]", msg)
    return msg


def _load_env_file_defaults(env_path: Path) -> None:
    """Populate unset os.environ values from a KEY=VALUE file without echoing them."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ and val:
            os.environ[key] = val


def _check_groq(settings: Settings) -> dict[str, object]:
    api_key = settings.resolved_llm_api_key
    if not api_key:
        return {
            "check": "groq",
            "status": "FAIL",
            "detail": "Neither RETURNIQ_GROQ_API_KEY nor RETURNIQ_LLM_API_KEY is configured.",
        }
    client = ExternalLLMClient(settings)
    try:
        turn = client.chat_with_tools(
            messages=[
                {
                    "role": "system",
                    "content": 'Return strictly valid JSON: {"status":"ok","smoke":true}.',
                },
                {"role": "user", "content": "Groq connectivity smoke check"},
            ],
            tools=[],
        )
        content = str(turn.get("content") or "")
        parsed = _safe_parse_llm_json(content)
        return {
            "check": "groq",
            "status": "PASS",
            "provider": settings.llm_provider,
            "model_used": turn.get("model_used"),
            "json_parsed": bool(parsed),
        }
    except Exception as exc:
        return {
            "check": "groq",
            "status": "FAIL",
            "provider": settings.llm_provider,
            "detail": f"Groq API request failed ({_sanitize_error(exc)})",
        }


def _supabase_headers(service_role_key: str) -> dict[str, str]:
    return {
        "apikey": service_role_key,
        "Authorization": f"Bearer {service_role_key}",
        "Accept": "application/json",
    }


def _check_supabase(settings: Settings) -> dict[str, object]:
    if not settings.supabase_configured:
        return {
            "check": "supabase",
            "status": "FAIL",
            "detail": "RETURNIQ_SUPABASE_URL and RETURNIQ_SUPABASE_SERVICE_ROLE_KEY must be set.",
        }
    base_url = str(settings.supabase_url).rstrip("/")
    headers = _supabase_headers(str(settings.supabase_service_role_key))
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(f"{base_url}/rest/v1/investigations?select=id&limit=1", headers=headers)
        if resp.status_code == 200:
            jwt_secret_present = bool(settings.supabase_jwt_secret and len(settings.supabase_jwt_secret.strip()) >= 16)
            return {
                "check": "supabase",
                "status": "PASS",
                "http_status": resp.status_code,
                "jwt_secret_configured": jwt_secret_present,
            }
        return {
            "check": "supabase",
            "status": "FAIL",
            "http_status": resp.status_code,
            "detail": resp.text[:200],
        }
    except Exception as exc:
        return {
            "check": "supabase",
            "status": "FAIL",
            "detail": f"Supabase connection failed ({_sanitize_error(exc)})",
        }


def _check_migration003(settings: Settings) -> dict[str, object]:
    if not settings.supabase_configured:
        return {
            "check": "migration003",
            "status": "FAIL",
            "detail": "RETURNIQ_SUPABASE_URL and RETURNIQ_SUPABASE_SERVICE_ROLE_KEY must be set.",
        }
    base_url = str(settings.supabase_url).rstrip("/")
    headers = _supabase_headers(str(settings.supabase_service_role_key))
    table_status: dict[str, int | str] = {}
    try:
        with httpx.Client(timeout=10.0) as client:
            for tbl in ("n8n_workflows", "escalation_automations"):
                resp = client.get(f"{base_url}/rest/v1/{tbl}?select=id&limit=1", headers=headers)
                table_status[tbl] = resp.status_code
        all_ok = all(code == 200 for code in table_status.values())
        return {
            "check": "migration003",
            "status": "PASS" if all_ok else "FAIL",
            "tables": table_status,
            "hint": (
                None
                if all_ok
                else "Apply FULL_CODE/backend-trueclaim/configs/migrations/003_stage2_n8n_escalations.sql in Supabase SQL Editor."
            ),
        }
    except Exception as exc:
        return {
            "check": "migration003",
            "status": "FAIL",
            "detail": f"Migration check failed ({_sanitize_error(exc)})",
        }


def _check_n8n_e2e(backend_url: str, n8n_url: str, org_id: str) -> dict[str, object]:
    webhook_header = (os.environ.get("N8N_STAGE2_WEBHOOK_HEADER_NAME") or "X-Webhook-Token").strip()
    webhook_secret = (os.environ.get("N8N_STAGE2_WEBHOOK_SECRET") or "").strip()
    if not webhook_secret:
        return {
            "check": "n8n",
            "status": "FAIL",
            "detail": "N8N_STAGE2_WEBHOOK_SECRET environment variable must be set for authenticated smoke testing.",
        }

    backend_base = backend_url.rstrip("/")
    n8n_base = n8n_url.rstrip("/")
    webhook_url = f"{n8n_base}/webhook/trueclaim/escalation"
    smoke_suffix = uuid.uuid4().hex[:8].upper()
    smoke_ret = f"RET-SMOKE-{smoke_suffix}"

    try:
        with httpx.Client(timeout=20.0) as client:
            b_health = client.get(f"{backend_base}/health")
            if b_health.status_code != 200:
                return {
                    "check": "n8n",
                    "status": "FAIL",
                    "detail": f"Backend /health returned HTTP {b_health.status_code}",
                }
            n_health = client.get(f"{n8n_base}/healthz")
            if n_health.status_code != 200:
                return {
                    "check": "n8n",
                    "status": "FAIL",
                    "detail": f"n8n /healthz returned HTTP {n_health.status_code}",
                }

            # 1. Negative security control: unauthenticated caller must fail closed
            unauth = client.post(webhook_url, json={"organization_id": org_id, "return_id": smoke_ret})
            if unauth.status_code not in (401, 403):
                return {
                    "check": "n8n",
                    "status": "FAIL",
                    "detail": f"Expected unauthenticated webhook rejection (401/403), got HTTP {unauth.status_code}",
                }

            # 2. Untrusted organization check
            auth_headers = {webhook_header: webhook_secret}
            untrusted = client.post(
                webhook_url,
                headers=auth_headers,
                json={"organization_id": "org_untrusted_smoke_check", "return_id": smoke_ret},
            )
            if untrusted.status_code != 403:
                return {
                    "check": "n8n",
                    "status": "FAIL",
                    "detail": f"Expected untrusted organization 403, got HTTP {untrusted.status_code}",
                }

            # 3. Authenticated safe non-merchant dry smoke call -> routes cleanly to human_review_required
            smoke_res = client.post(
                webhook_url,
                headers=auth_headers,
                json={
                    "organization_id": org_id,
                    "return_id": smoke_ret,
                    "n8n_execution_id": f"smoke_{smoke_suffix.lower()}",
                    "trigger_reason": "deployment_smoke_test_no_action",
                    "n8n_item_data": {
                        "return_id": smoke_ret,
                        "stage1_decision": "escalate",
                        "smoke_test": True,
                    },
                },
            )
            if smoke_res.status_code != 200:
                return {
                    "check": "n8n",
                    "status": "FAIL",
                    "http_status": smoke_res.status_code,
                    "detail": smoke_res.text[:250],
                }
            body = smoke_res.json()
            safe_human_review = (
                body.get("routing_outcome") == "review"
                and body.get("human_review_required") is True
                and isinstance(body.get("human_review"), dict)
                and body["human_review"].get("review_queue_persisted") is False
            )
            return {
                "check": "n8n",
                "status": "PASS" if safe_human_review else "FAIL",
                "unauth_status": unauth.status_code,
                "untrusted_org_status": untrusted.status_code,
                "smoke_http_status": smoke_res.status_code,
                "routing_outcome": body.get("routing_outcome"),
                "stage2_record_id": body.get("stage2_escalation_record_id"),
                "merchant_action": body.get("merchant_action"),
                "review_queue_persisted": (body.get("human_review") or {}).get("review_queue_persisted"),
            }
    except Exception as exc:
        return {
            "check": "n8n",
            "status": "FAIL",
            "detail": f"n8n smoke request failed ({_sanitize_error(exc)})",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="TrueClaim Stage-2 external integration smoke tests.")
    parser.add_argument(
        "--check",
        choices=["groq", "supabase", "migration003", "n8n", "all"],
        default="all",
    )
    parser.add_argument("--backend-url", default="http://127.0.0.1:8000")
    parser.add_argument("--n8n-url", default="http://127.0.0.1:5678")
    parser.add_argument("--org-id", default="org_demo")
    args = parser.parse_args()

    _load_env_file_defaults(REPO_ROOT / ".env.docker")
    settings = Settings(_env_file=BACKEND_DIR / ".env")

    targets = ["groq", "supabase", "migration003", "n8n"] if args.check == "all" else [args.check]
    results: list[dict[str, object]] = []
    for target in targets:
        if target == "groq":
            results.append(_check_groq(settings))
        elif target == "supabase":
            results.append(_check_supabase(settings))
        elif target == "migration003":
            results.append(_check_migration003(settings))
        elif target == "n8n":
            results.append(_check_n8n_e2e(args.backend_url, args.n8n_url, args.org_id))

    print(json.dumps({"results": results}, indent=2))
    return 0 if all(item.get("status") == "PASS" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
