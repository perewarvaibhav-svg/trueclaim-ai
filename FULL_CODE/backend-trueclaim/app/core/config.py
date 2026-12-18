"""Environment-based application configuration using Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.constants import RuntimeMode
from app.core.exceptions import ConfigurationError


BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env files."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="RETURNIQ_",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "ReturnIQ Core AI Backend"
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
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    cors_allow_credentials: bool = True
    cors_allow_methods: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    )
    cors_allow_headers: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["*"])

    # ML Model Artifacts & R2 Workspace Data
    models_dir: Path = BASE_DIR / "models"
    catboost_model_filename: str = "catboost_return_classifier.cbm"
    model_metadata_filename: str = "model_metadata.json"
    calibrator_filename: str = "probability_calibrator.joblib"
    r2_feature_artifacts_filename: str = "r2_feature_artifacts.joblib"
    r2_test_scored_filename: str = "r2_test_scored.csv"
    r2_data_dir: Path = BASE_DIR.parent / "data"
    r2_submission_dir: Path = BASE_DIR.parent.parent / "submission"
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

    # External LLM API for Automated Return Investigation Agent & Copilot (Groq default)
    llm_provider: str = "groq"  # "groq" | "openai" | "anthropic" | "gemini" | "openai_compatible"
    llm_api_key: str | None = None
    groq_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("RETURNIQ_GROQ_API_KEY", "GROQ_API_KEY", "TRUECLAIM_GROQ_API_KEY"),
    )
    llm_model: str = "openai/gpt-oss-120b"
    llm_fallback_models: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
    )
    llm_base_url: str | None = "https://api.groq.com/openai/v1"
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

    @field_validator(
        "cors_origins",
        "cors_allow_methods",
        "cors_allow_headers",
        "llm_fallback_models",
        mode="before",
    )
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
    def r2_feature_artifacts_path(self) -> Path:
        return Path(self.models_dir) / self.r2_feature_artifacts_filename

    @property
    def r2_test_scored_path(self) -> Path:
        return Path(self.models_dir) / self.r2_test_scored_filename

    @property
    def is_mock_mode(self) -> bool:
        return self.runtime_mode == RuntimeMode.MOCK_DEVELOPMENT

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_role_key)

    @property
    def resolved_llm_api_key(self) -> str | None:
        if self.llm_api_key and self.llm_api_key.strip():
            return self.llm_api_key.strip()
        if self.llm_provider.lower().strip() == "groq" and self.groq_api_key and self.groq_api_key.strip():
            return self.groq_api_key.strip()
        return None

    @property
    def available_llm_models(self) -> list[str]:
        """Return ordered unique usable models (primary followed by provider-compatible fallbacks)."""
        provider = self.llm_provider.lower().strip()
        fallbacks = (
            self.llm_fallback_models
            if provider == "groq"
            else [m for m in self.llm_fallback_models if m not in {"qwen/qwen3.8-27b", "openai/gpt-oss-20b"}]
        )
        ordered: list[str] = []
        for candidate in (self.llm_model, *fallbacks):
            cleaned = candidate.strip()
            if cleaned and cleaned not in ordered:
                ordered.append(cleaned)
        return ordered

    @property
    def resolved_llm_base_url(self) -> str:
        if self.llm_base_url and self.llm_base_url.strip():
            return self.llm_base_url.strip().rstrip("/")
        if self.llm_provider.lower().strip() == "groq":
            return "https://api.groq.com/openai/v1"
        return "https://api.openai.com/v1"


    def validate_startup_configuration(self) -> None:
        """Fail fast on insecure or inconsistent runtime/persistence settings."""
        if self.persistence_backend == "supabase" and not self.supabase_configured:
            raise ConfigurationError(
                "RETURNIQ_PERSISTENCE_BACKEND='supabase' requires RETURNIQ_SUPABASE_URL and "
                "RETURNIQ_SUPABASE_SERVICE_ROLE_KEY."
            )
        if self.require_verified_auth and not (
            self.supabase_jwt_secret and self.supabase_jwt_secret.strip()
        ):
            raise ConfigurationError(
                "RETURNIQ_REQUIRE_VERIFIED_AUTH=true requires RETURNIQ_SUPABASE_JWT_SECRET."
            )
        if self.environment.strip().lower() == "production":
            if not self.require_verified_auth:
                raise ConfigurationError(
                    "RETURNIQ_ENVIRONMENT='production' must not disable verified authentication "
                    "(set RETURNIQ_REQUIRE_VERIFIED_AUTH=true)."
                )
            if "*" in self.cors_origins and self.cors_allow_credentials:
                raise ConfigurationError(
                    "Wildcard CORS origin '*' with credentials enabled is forbidden when "
                    "RETURNIQ_ENVIRONMENT='production'."
                )
            if (
                self.n8n_webhook_shared_secret is not None
                and self.n8n_webhook_shared_secret.strip()
                and len(self.n8n_webhook_shared_secret.strip()) < 16
            ):
                raise ConfigurationError(
                    "RETURNIQ_N8N_WEBHOOK_SHARED_SECRET must be at least 16 characters in production."
                )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
