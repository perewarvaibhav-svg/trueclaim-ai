"""Environment-based application configuration using Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import RuntimeMode


BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env files."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="TRUECLAIM_",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "TrueClaim Core AI Backend"
    app_version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"
    environment: str = "development"
    runtime_mode: RuntimeMode = RuntimeMode.PRODUCTION
    log_level: str = "INFO"
    log_json: bool = True

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    # CORS (comma-separated string or JSON list in env)
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    cors_allow_credentials: bool = True
    cors_allow_methods: list[str] = Field(default_factory=lambda: ["GET", "POST", "OPTIONS"])
    cors_allow_headers: list[str] = Field(default_factory=lambda: ["*"])

    # ML Model Artifacts
    models_dir: Path = BASE_DIR / "models"
    catboost_model_filename: str = "catboost_return_classifier.cbm"
    model_metadata_filename: str = "model_metadata.json"
    calibrator_filename: str = "probability_calibrator.joblib"
    model_version_fallback: str = "untrained-0.0.0"

    # NLP Configuration (Hugging Face Transformers)
    nlp_model_name: str = "xlm-roberta-base"
    nlp_local_model_path: Path | None = None
    nlp_local_files_only: bool = True
    nlp_max_length: int = 256
    nlp_device: str = "cpu"

    # Decision Engine
    cost_matrix_path: Path = BASE_DIR / "configs" / "cost_matrix.json"
    decision_engine_version: str = "1.0.0"
    require_human_review_above_abuse_prob: float = 0.25
    require_human_review_below_confidence: float = 0.70

    # Risk Fusion Weights (calibration + NLP + behavioural fusion)
    risk_fusion_ml_weight: float = 0.70
    risk_fusion_nlp_weight: float = 0.15
    risk_fusion_behavioural_weight: float = 0.15

    # Batch limits
    max_batch_size: int = 100

    # Persistence & Supabase PostgreSQL integration (kept separate from model logic)
    persistence_backend: str = "memory"  # "memory" or "supabase"
    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    supabase_jwt_secret: str | None = None
    supabase_jwt_audience: str = "authenticated"
    supabase_schema: str = "public"
    supabase_predictions_table: str = "return_predictions"
    supabase_timeout_seconds: float = 5.0
    require_verified_auth: bool = False

    # External LLM API for Automated Return Investigation Agent
    llm_provider: str = "openai"  # "openai" | "anthropic" | "gemini" | "openai_compatible"
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_base_url: str | None = None
    llm_timeout_seconds: float = 30.0
    llm_max_iterations: int = 5
    llm_temperature: float = 0.1

    # Integration metadata (e.g., n8n WF-03 webhook / Next.js)
    n8n_integration_enabled: bool = True
    n8n_webhook_shared_secret: str | None = None

    # E-commerce Integration Layer Security & OAuth (all loaded from env, never hardcoded)
    credential_encryption_key: str | None = None
    oauth_redirect_base_url: str = "http://localhost:8000/api/v1/integrations"
    integration_max_retries: int = 3
    integration_backoff_base_seconds: float = 0.5
    integration_request_timeout_seconds: float = 10.0

    # Shopify OAuth / Webhook credentials (optional; mock adapter used in dev if unset)
    shopify_client_id: str | None = None
    shopify_client_secret: str | None = None
    shopify_webhook_secret: str | None = None
    shopify_api_version: str = "2024-10"

    # WooCommerce OAuth / Webhook credentials
    woocommerce_client_key: str | None = None
    woocommerce_client_secret: str | None = None
    woocommerce_webhook_secret: str | None = None

    # Amazon SP-API LWA / App credentials
    amazon_lwa_client_id: str | None = None
    amazon_lwa_client_secret: str | None = None
    amazon_app_id: str | None = None
    amazon_webhook_secret: str | None = None
    amazon_sp_api_region: str = "na"

    @field_validator("cors_origins", "cors_allow_methods", "cors_allow_headers", mode="before")
    @classmethod
    def _parse_comma_separated_list(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                import json

                return json.loads(stripped)
            return [item.strip() for item in stripped.split(",") if item.strip()]
        return value

    @field_validator("persistence_backend")
    @classmethod
    def _validate_persistence_backend(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"memory", "supabase"}:
            raise ValueError("persistence_backend must be 'memory' or 'supabase'")
        return normalized

    @property
    def catboost_model_path(self) -> Path:
        return Path(self.models_dir) / self.catboost_model_filename

    @property
    def model_metadata_path(self) -> Path:
        return Path(self.models_dir) / self.model_metadata_filename

    @property
    def calibrator_path(self) -> Path:
        return Path(self.models_dir) / self.calibrator_filename

    @property
    def is_mock_mode(self) -> bool:
        return self.runtime_mode == RuntimeMode.MOCK_DEVELOPMENT

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_role_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
