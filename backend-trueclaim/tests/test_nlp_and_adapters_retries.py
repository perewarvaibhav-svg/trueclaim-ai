"""Tests for multilingual NLP, Fernet encryption, and adapter retry/rate-limit handling."""

from datetime import datetime, timezone
from unittest.mock import patch

import httpx
import pytest

from app.core.config import Settings
from app.core.constants import NLPStatus, RuntimeMode
from app.core.exceptions import IntegrationError, PlatformRateLimitError
from app.db.models import PlatformType
from app.features.preprocessing import ReturnPreprocessor
from app.integrations.adapters.shopify import ShopifyAdapter
from app.integrations.security import CredentialEncryptor
from app.nlp.analyzer import MultilingualReturnNLPAnalyzer
from app.schemas.return_data import ReturnAnalysisPayload


def test_multilingual_nlp_metadata_and_mock_mode(sample_payload: dict) -> None:
    prep = ReturnPreprocessor()
    sample_payload["return_request"]["reason_text"] = "違う商品が届きました。サイズが合いません。"
    sample_payload["return_request"]["language"] = "ja"
    record = prep.preprocess(ReturnAnalysisPayload(**sample_payload))

    prod_nlp = MultilingualReturnNLPAnalyzer(
        Settings(runtime_mode=RuntimeMode.PRODUCTION, nlp_local_files_only=True)
    )
    res_prod = prod_nlp.analyze(record)
    assert res_prod.nlp_status == NLPStatus.MODEL_NOT_LOADED
    assert res_prod.script_type == "cjk"
    assert res_prod.detected_language == "ja"
    assert res_prod.class_signal_scores is None

    mock_nlp = MultilingualReturnNLPAnalyzer(
        Settings(runtime_mode=RuntimeMode.MOCK_DEVELOPMENT, nlp_local_files_only=True)
    )
    res_mock = mock_nlp.analyze(record)
    assert res_mock.nlp_status == NLPStatus.MOCK_DEVELOPMENT
    assert res_mock.is_mock is True
    assert res_mock.class_signal_scores is not None


def test_credential_encryptor_roundtrip_and_wrong_key() -> None:
    from cryptography.fernet import Fernet

    key1 = Fernet.generate_key().decode("utf-8")
    key2 = Fernet.generate_key().decode("utf-8")
    enc1 = CredentialEncryptor(Settings(credential_encryption_key=key1))
    enc2 = CredentialEncryptor(Settings(credential_encryption_key=key2))

    ciphertext = enc1.encrypt_dict({"access_token": "secret_abc", "refresh_token": "ref_xyz"})
    assert "secret_abc" not in ciphertext
    assert enc1.decrypt_dict(ciphertext)["access_token"] == "secret_abc"

    with pytest.raises(IntegrationError):
        enc2.decrypt_dict(ciphertext)


def test_adapter_retry_on_429_and_rate_limit_exhaustion() -> None:
    settings = Settings(
        integration_max_retries=2,
        integration_backoff_base_seconds=0.01,
    )
    adapter = ShopifyAdapter(settings)

    req = httpx.Request("GET", "https://example.myshopify.com/admin/api/2024-10/orders.json")
    rate_limited_resp = httpx.Response(429, headers={"Retry-After": "0.01"}, request=req)
    ok_resp = {"orders": []}

    attempts = {"count": 0}

    def flaky_call() -> dict:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise httpx.HTTPStatusError("rate limited", request=req, response=rate_limited_resp)
        return ok_resp

    with patch("time.sleep", return_value=None):
        assert adapter.execute_with_retries("test_op", flaky_call) == ok_resp
    assert attempts["count"] == 3

    def always_429() -> dict:
        raise httpx.HTTPStatusError("rate limited", request=req, response=rate_limited_resp)

    with patch("time.sleep", return_value=None), pytest.raises(PlatformRateLimitError):
        adapter.execute_with_retries("test_op_fail", always_429)
