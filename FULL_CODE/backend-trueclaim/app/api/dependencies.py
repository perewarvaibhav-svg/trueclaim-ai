"""FastAPI dependency injection container for ReturnIQ services and auth."""

from functools import lru_cache

from fastapi import Depends, Header

from app.agents.escalation_agent import EscalationAutomationAgent
from app.agents.investigation_agent import ReturnInvestigationAgent
from app.core.auth import AuthContext, resolve_auth_context, resolve_escalation_auth_context
from app.core.config import Settings, get_settings
from app.decision_engine.engine import CostSensitiveDecisionEngine
from app.explainability.shap_explainer import ReturnShapExplainer
from app.features.behavioural import CustomerBehaviouralAnalyzer
from app.features.engineering import StructuredFeatureEngineer
from app.features.preprocessing import ReturnPreprocessor
from app.integrations.registry import PlatformAdapterRegistry
from app.integrations.security import CredentialEncryptor
from app.ml.adaptive_evidence import AdaptiveEvidenceEngine
from app.ml.calibration import ProbabilityCalibratorAndRiskFuser
from app.ml.classifier import CatBoostReturnClassifier
from app.ml.counterfactual import CounterfactualAnalyzer
from app.ml.product_insights import ProductInsightsAnalyzer
from app.nlp.analyzer import MultilingualReturnNLPAnalyzer
from app.services.counterfactual_service import CounterfactualService
from app.services.domain_services import (
    DecisionService,
    ExplanationService,
    ProductInsightsService,
)
from app.services.dossier_service import DossierService
from app.services.escalation_service import EscalationService
from app.services.evidence_service import EvidenceService
from app.services.integration_service import IntegrationService
from app.services.investigation_service import InvestigationService
from app.services.persistence import PredictionAndIntegrationRepository
from app.services.prediction_service import PredictionService
from app.services.r2_workspace_service import R2WorkspaceService


class ServiceContainer:
    """Singleton container holding initialized stateless/artifact-backed components."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.repository = PredictionAndIntegrationRepository(settings)
        self.preprocessor = ReturnPreprocessor()
        self.behavioural_analyzer = CustomerBehaviouralAnalyzer()
        self.nlp_analyzer = MultilingualReturnNLPAnalyzer(settings)
        self.feature_engineer = StructuredFeatureEngineer(settings)
        self.classifier = CatBoostReturnClassifier(settings)
        self.calibrator = ProbabilityCalibratorAndRiskFuser(settings)
        self.shap_explainer = ReturnShapExplainer(settings, self.classifier)
        self.decision_engine = CostSensitiveDecisionEngine(settings)
        self.product_insights_analyzer = ProductInsightsAnalyzer()

        self.prediction_service = PredictionService(
            settings=settings,
            preprocessor=self.preprocessor,
            behavioural_analyzer=self.behavioural_analyzer,
            nlp_analyzer=self.nlp_analyzer,
            feature_engineer=self.feature_engineer,
            classifier=self.classifier,
            calibrator=self.calibrator,
            shap_explainer=self.shap_explainer,
            decision_engine=self.decision_engine,
            repository=self.repository,
        )
        self.decision_service = DecisionService(self.decision_engine)
        self.explanation_service = ExplanationService(
            preprocessor=self.preprocessor,
            behavioural_analyzer=self.behavioural_analyzer,
            nlp_analyzer=self.nlp_analyzer,
            feature_engineer=self.feature_engineer,
            classifier=self.classifier,
            shap_explainer=self.shap_explainer,
            repository=self.repository,
        )
        self.product_service = ProductInsightsService(
            analyzer=self.product_insights_analyzer,
            repository=self.repository,
        )

        # Modular E-commerce Integration Layer
        self.adapter_registry = PlatformAdapterRegistry(settings)
        self.credential_encryptor = CredentialEncryptor(settings)
        self.integration_service = IntegrationService(
            settings=settings,
            registry=self.adapter_registry,
            encryptor=self.credential_encryptor,
            repository=self.repository,
            prediction_service=self.prediction_service,
        )

        # Expansion AI & Workflow Services
        self.adaptive_evidence_engine = AdaptiveEvidenceEngine()
        self.counterfactual_analyzer = CounterfactualAnalyzer(
            preprocessor=self.preprocessor,
            behavioural_analyzer=self.behavioural_analyzer,
            nlp_analyzer=self.nlp_analyzer,
            feature_engineer=self.feature_engineer,
            classifier=self.classifier,
            calibrator=self.calibrator,
            decision_engine=self.decision_engine,
        )
        self.investigation_agent = ReturnInvestigationAgent(
            settings=settings,
            repository=self.repository,
            product_analyzer=self.product_insights_analyzer,
            adaptive_evidence=self.adaptive_evidence_engine,
            counterfactual_analyzer=self.counterfactual_analyzer,
        )

        self.evidence_service = EvidenceService(
            repository=self.repository,
            adaptive_engine=self.adaptive_evidence_engine,
        )
        self.dossier_service = DossierService(repository=self.repository)
        self.investigation_service = InvestigationService(
            repository=self.repository,
            prediction_service=self.prediction_service,
            agent=self.investigation_agent,
        )
        self.counterfactual_service = CounterfactualService(
            repository=self.repository,
            analyzer=self.counterfactual_analyzer,
        )
        self.r2_workspace_service = R2WorkspaceService(
            settings=settings,
            classifier=self.classifier,
            preprocessor=self.preprocessor,
            behavioural_analyzer=self.behavioural_analyzer,
            nlp_analyzer=self.nlp_analyzer,
            feature_engineer=self.feature_engineer,
            calibrator=self.calibrator,
            shap_explainer=self.shap_explainer,
            decision_engine=self.decision_engine,
            repository=self.repository,
            investigation_agent=self.investigation_agent,
        )
        self.product_service = ProductInsightsService(
            analyzer=self.product_insights_analyzer,
            repository=self.repository,
            r2_workspace_service=self.r2_workspace_service,
        )
        self.escalation_agent = EscalationAutomationAgent(
            settings=settings,
            repository=self.repository,
            product_analyzer=self.product_insights_analyzer,
            adaptive_evidence=self.adaptive_evidence_engine,
            counterfactual_analyzer=self.counterfactual_analyzer,
            r2_workspace_service=self.r2_workspace_service,
        )
        self.escalation_service = EscalationService(
            repository=self.repository,
            prediction_service=self.prediction_service,
            escalation_agent=self.escalation_agent,
            r2_workspace_service=self.r2_workspace_service,
        )


@lru_cache(maxsize=1)
def get_container() -> ServiceContainer:
    """Return cached ServiceContainer instance."""
    return ServiceContainer(get_settings())


def get_auth_context(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_organization_id: str | None = Header(default=None, alias="X-Organization-ID"),
    x_actor_id: str | None = Header(default=None, alias="X-Actor-ID"),
    container: ServiceContainer = Depends(get_container),
) -> AuthContext:
    """Verify JWT (when configured/required) and enforce organization isolation."""
    return resolve_auth_context(
        settings=container.settings,
        authorization=authorization,
        x_organization_id=x_organization_id,
        x_actor_id=x_actor_id,
    )


def get_optional_organization_id(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_organization_id: str | None = Header(default=None, alias="X-Organization-ID"),
    x_actor_id: str | None = Header(default=None, alias="X-Actor-ID"),
    container: ServiceContainer = Depends(get_container),
) -> str | None:
    """Resolve organization_id if provided via JWT or header, without breaking unauthenticated callers."""
    if not authorization and not x_organization_id and not container.settings.require_verified_auth:
        return None
    ctx = resolve_auth_context(
        settings=container.settings,
        authorization=authorization,
        x_organization_id=x_organization_id,
        x_actor_id=x_actor_id,
    )
    return ctx.organization_id


def get_organization_id(
    auth_ctx: AuthContext = Depends(get_auth_context),
) -> str:
    """Enforce mandatory organization-level isolation on tenant-scoped endpoints."""
    return auth_ctx.organization_id


def get_escalation_auth_context(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_organization_id: str | None = Header(default=None, alias="X-Organization-ID"),
    x_actor_id: str | None = Header(default=None, alias="X-Actor-ID"),
    x_returniq_n8n_secret: str | None = Header(default=None, alias="X-ReturnIQ-N8N-Secret"),
    container: ServiceContainer = Depends(get_container),
) -> AuthContext:
    """Authenticate Stage-2 escalation requests via JWT or verified n8n shared secret."""
    return resolve_escalation_auth_context(
        settings=container.settings,
        authorization=authorization,
        x_organization_id=x_organization_id,
        x_actor_id=x_actor_id,
        x_n8n_secret=x_returniq_n8n_secret,
    )
