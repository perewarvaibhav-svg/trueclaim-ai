"""Tests for the E-commerce Integration Layer: OAuth, org isolation, encryption, normalization, sync, webhooks, n8n."""

import base64
import hashlib
import hmac
import json

from fastapi.testclient import TestClient


def _shopify_hmac_b64(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def test_list_supported_platforms_and_amazon_pii_constraints(mock_client: TestClient) -> None:
    resp = mock_client.get("/api/v1/integrations")
    assert resp.status_code == 200
    platforms = {p["platform"]: p for p in resp.json()["platforms"]}
    assert set(platforms.keys()) == {"shopify", "woocommerce", "amazon_sp_api"}
    assert platforms["amazon_sp_api"]["pii_restricted"] is True
    assert platforms["amazon_sp_api"]["requires_platform_approval"] is True


def test_oauth_flow_encryption_org_isolation_and_sync(mock_client: TestClient) -> None:
    org_a = {"X-Organization-ID": "org_alpha"}
    org_b = {"X-Organization-ID": "org_beta"}

    # Missing org header is rejected
    no_org = mock_client.get("/api/v1/integrations/connections")
    assert no_org.status_code == 422

    # 1. Initiate Shopify OAuth for org_alpha
    conn_resp = mock_client.post(
        "/api/v1/integrations/shopify/connect",
        headers=org_a,
        json={"store_identifier": "alpha-store", "store_domain": "alpha-store.myshopify.com"},
    )
    assert conn_resp.status_code == 201
    conn_data = conn_resp.json()
    conn_id = conn_data["connection_id"]
    state = conn_data["oauth_state"]
    assert "alpha-store.myshopify.com/admin/oauth/authorize" in conn_data["authorization_url"]

    # 2. Complete OAuth callback
    cb_resp = mock_client.get(
        f"/api/v1/integrations/shopify/callback?code=auth_code_123&state={state}"
    )
    assert cb_resp.status_code == 200
    cb_conn = cb_resp.json()["connection"]
    assert cb_conn["status"] == "connected"
    assert cb_conn["has_credentials"] is True
    # Ensure tokens & encrypted credentials are NEVER exposed to frontend
    raw_cb_text = json.dumps(cb_resp.json())
    assert "access_token" not in raw_cb_text
    assert "encrypted_credentials" not in raw_cb_text
    assert "shpat_mock" not in raw_cb_text

    # 3. Organization isolation: org_beta cannot see or sync org_alpha's connection
    list_b = mock_client.get("/api/v1/integrations/connections", headers=org_b)
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0

    sync_b = mock_client.post(f"/api/v1/integrations/{conn_id}/sync", headers=org_b)
    assert sync_b.status_code == 404

    del_b = mock_client.delete(f"/api/v1/integrations/connections/{conn_id}", headers=org_b)
    assert del_b.status_code == 404

    # 4. Trigger sync for org_alpha (fetches mock Shopify return, normalizes, runs AI pipeline)
    sync_a = mock_client.post(
        f"/api/v1/integrations/{conn_id}/sync",
        headers=org_a,
        json={"job_type": "initial_sync", "limit": 10, "run_ai_analysis": True},
    )
    assert sync_a.status_code == 200
    sync_body = sync_a.json()
    assert sync_body["job"]["status"] == "completed"
    assert sync_body["job"]["records_fetched"] == 1
    assert sync_body["job"]["records_normalized"] == 1
    assert sync_body["job"]["records_analyzed"] == 1
    assert len(sync_body["prediction_ids"]) == 1

    # 5. Check connection status
    status_resp = mock_client.get(f"/api/v1/integrations/{conn_id}/status", headers=org_a)
    assert status_resp.status_code == 200
    assert status_resp.json()["latest_sync_job"]["id"] == sync_body["job"]["id"]

    # 6. Delete connection for org_alpha
    del_a = mock_client.delete(f"/api/v1/integrations/connections/{conn_id}", headers=org_a)
    assert del_a.status_code == 200
    assert del_a.json()["deleted"] is True


def test_webhook_signature_verification_and_idempotency(mock_client: TestClient) -> None:
    payload = {
        "id": 771122,
        "created_at": "2026-11-28T10:00:00Z",
        "total_price": "95.00",
        "currency": "USD",
        "customer": {"id": 441, "orders_count": 3, "total_spent": "250.00", "verified_email": True},
        "line_items": [{"id": 91, "product_id": 502, "sku": "SHP-SKU-91", "quantity": 1, "price": "95.00"}],
        "refunds": [{"id": 8821, "created_at": "2026-12-01T12:00:00Z", "note": "Wrong size ordered"}],
    }
    raw_bytes = json.dumps(payload).encode("utf-8")

    # Tampered/missing signature -> 401
    bad_resp = mock_client.post(
        "/api/v1/integrations/shopify/webhooks",
        content=raw_bytes,
        headers={
            "Content-Type": "application/json",
            "X-Shopify-Hmac-Sha256": "invalid_signature",
            "X-Shopify-Topic": "refunds/create",
            "X-Shopify-Webhook-Id": "evt_771122",
        },
    )
    assert bad_resp.status_code == 401

    valid_sig = _shopify_hmac_b64(raw_bytes, "test_shopify_secret")
    headers = {
        "Content-Type": "application/json",
        "X-Shopify-Hmac-Sha256": valid_sig,
        "X-Shopify-Topic": "refunds/create",
        "X-Shopify-Webhook-Id": "evt_771122",
        "X-Shopify-Shop-Domain": "alpha-store.myshopify.com",
    }

    first_resp = mock_client.post(
        "/api/v1/integrations/shopify/webhooks",
        content=raw_bytes,
        headers=headers,
    )
    assert first_resp.status_code == 200
    first_data = first_resp.json()
    assert first_data["signature_verified"] is True
    assert first_data["duplicate"] is False
    assert first_data["status"] == "processed"
    assert first_data["prediction_id"] is not None

    # Replay exact same webhook -> idempotently ignored
    replay_resp = mock_client.post(
        "/api/v1/integrations/shopify/webhooks",
        content=raw_bytes,
        headers=headers,
    )
    assert replay_resp.status_code == 200
    replay_data = replay_resp.json()
    assert replay_data["duplicate"] is True
    assert replay_data["status"] == "duplicate_ignored"
    assert replay_data["prediction_id"] == first_data["prediction_id"]


def test_amazon_and_woocommerce_normalization_and_n8n_contracts(
    mock_client: TestClient,
) -> None:
    org_headers = {"X-Organization-ID": "org_multi"}

    # Connect & sync Amazon SP-API (verifies PII-restricted normalization works cleanly)
    amz_conn = mock_client.post(
        "/api/v1/integrations/amazon_sp_api/connect",
        headers=org_headers,
        json={"store_identifier": "A2EUQ1WTGCTBG2"},
    ).json()
    mock_client.get(
        f"/api/v1/integrations/amazon_sp_api/callback?code=lwa_code&state={amz_conn['oauth_state']}&selling_partner_id=A2EUQ1WTGCTBG2"
    )
    amz_sync = mock_client.post(
        f"/api/v1/integrations/{amz_conn['connection_id']}/sync",
        headers=org_headers,
    )
    assert amz_sync.status_code == 200
    assert amz_sync.json()["job"]["records_analyzed"] == 1

    # Connect & sync WooCommerce
    wc_conn = mock_client.post(
        "/api/v1/integrations/woocommerce/connect",
        headers=org_headers,
        json={"store_identifier": "woo-eu-shop", "store_domain": "https://shop.example.de"},
    ).json()
    mock_client.get(
        f"/api/v1/integrations/woocommerce/callback?code=wc_code&state={wc_conn['oauth_state']}"
    )
    wc_sync = mock_client.post(
        f"/api/v1/integrations/{wc_conn['connection_id']}/sync",
        headers=org_headers,
    )
    assert wc_sync.status_code == 200
    assert wc_sync.json()["job"]["records_analyzed"] == 1

    # n8n contracts endpoint
    n8n_resp = mock_client.get("/api/v1/integrations/n8n/contracts")
    assert n8n_resp.status_code == 200
    keys = {c["workflow_key"] for c in n8n_resp.json()["contracts"]}
    assert {
        "wf_initial_sync",
        "wf_scheduled_sync",
        "wf_webhook_processing",
        "wf_retry_and_status_poll",
        "wf_investigation_trigger",
        "wf_adaptive_evidence_request",
        "wf_escalation_and_human_review",
        "wf_dispute_dossier_generation",
    }.issubset(keys)
