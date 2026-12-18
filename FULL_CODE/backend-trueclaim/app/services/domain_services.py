"""Standalone services for decision evaluation, SHAP explanations, and product insights."""

from datetime import datetime, timezone
from typing import Any

from app.core.constants import ReturnClass
from app.core.exceptions import DataValidationError, PredictionNotFoundError
from app.core.logging import request_id_ctx
from app.decision_engine.engine import CostSensitiveDecisionEngine
from app.explainability.shap_explainer import ReturnShapExplainer
from app.features.behavioural import CustomerBehaviouralAnalyzer
from app.features.engineering import StructuredFeatureEngineer
from app.features.preprocessing import ReturnPreprocessor
from app.ml.classifier import CatBoostReturnClassifier
from app.ml.product_insights import ProductInsightsAnalyzer
from app.nlp.analyzer import MultilingualReturnNLPAnalyzer
from app.schemas.api import (
    DecisionEvaluateRequest,
    DecisionEvaluateResponse,
    ExplanationGenerateRequest,
    ExplanationGenerateResponse,
    ProductInsightsResponse,
)
from app.schemas.decision import ShapExplanationsOutput
from app.services.persistence import PredictionAndIntegrationRepository


class DecisionService:
    """Service wrapper for standalone cost-sensitive decision evaluation."""

    def __init__(self, decision_engine: CostSensitiveDecisionEngine) -> None:
        self._engine = decision_engine

    def evaluate(self, request: DecisionEvaluateRequest) -> DecisionEvaluateResponse:
        result = self._engine.evaluate(
            class_probabilities=request.class_probabilities,
            prediction_status=request.prediction_status,
            confidence=request.confidence,
            cost_matrix_override=request.cost_matrix_override,
        )
        assert result.recommended_action is not None
        assert result.expected_cost is not None
        return DecisionEvaluateResponse(
            recommended_action=result.recommended_action,
            expected_cost=result.expected_cost,
            action_expected_costs=result.action_expected_costs,
            decision_engine_version=result.decision_engine_version,
            cost_matrix_version=result.cost_matrix_version,
            currency=result.currency,
            human_review_required=result.human_review_required,
            policy_note=result.policy_note,
            rationale=result.rationale,
            request_id=request_id_ctx.get(),
        )


class ExplanationService:
    """Service wrapper for standalone SHAP explanation generation."""

    def __init__(
        self,
        preprocessor: ReturnPreprocessor,
        behavioural_analyzer: CustomerBehaviouralAnalyzer,
        nlp_analyzer: MultilingualReturnNLPAnalyzer,
        feature_engineer: StructuredFeatureEngineer,
        classifier: CatBoostReturnClassifier,
        shap_explainer: ReturnShapExplainer,
        repository: PredictionAndIntegrationRepository,
    ) -> None:
        self._preprocessor = preprocessor
        self._behavioural = behavioural_analyzer
        self._nlp = nlp_analyzer
        self._feature_engineer = feature_engineer
        self._classifier = classifier
        self._shap = shap_explainer
        self._repository = repository

    def generate(self, request: ExplanationGenerateRequest) -> ExplanationGenerateResponse:
        if request.payload is not None:
            record = self._preprocessor.preprocess(request.payload)
            behavioural = self._behavioural.analyze(record)
            nlp_findings = self._nlp.analyze(record)
            engineered = self._feature_engineer.build_features(record, behavioural, nlp_findings)
            model_res = self._classifier.predict(engineered)

            target = request.target_class
            if target is None and model_res.probabilities is not None:
                top_cls, _ = model_res.probabilities.top_class()
                target = ReturnClass(top_cls)

            shap_out = self._shap.explain(
                features=engineered,
                target_class=target or ReturnClass.ABUSIVE,
                top_k=request.top_k,
            )
            return ExplanationGenerateResponse(
                prediction_id=request.prediction_id,
                model_version=model_res.model_version,
                explanations=shap_out,
                request_id=request_id_ctx.get(),
                generated_at=datetime.now(timezone.utc),
            )

        if request.prediction_id is not None:
            stored = self._repository.get_prediction(request.prediction_id)
            if stored is None:
                raise PredictionNotFoundError(
                    f"Prediction '{request.prediction_id}' was not found."
                )
            payload_data = stored.get("response_payload") or stored
            shap_raw = payload_data.get("shap_explanations")
            if not shap_raw:
                raise DataValidationError("Stored prediction does not contain SHAP explanations.")
            return ExplanationGenerateResponse(
                prediction_id=request.prediction_id,
                model_version=str(payload_data.get("model_version", self._classifier.model_version)),
                explanations=ShapExplanationsOutput(**shap_raw),
                request_id=request_id_ctx.get(),
                generated_at=datetime.now(timezone.utc),
            )

        raise DataValidationError("Either 'prediction_id' or 'payload' must be supplied.")


class ProductInsightsService:
    """Service wrapper for product-level return insights."""

    def __init__(
        self,
        analyzer: ProductInsightsAnalyzer,
        repository: PredictionAndIntegrationRepository,
        r2_workspace_service: Any = None,
    ) -> None:
        self._analyzer = analyzer
        self._repository = repository
        self._r2_workspace_service = r2_workspace_service

    def get_insights(self, product_id: str) -> ProductInsightsResponse:
        records = self._repository.list_predictions_for_product(product_id)
        if not records and self._r2_workspace_service is not None:
            records = self._r2_workspace_service.get_product_records(product_id)
        return self._analyzer.analyze_product_history(
            product_id=product_id,
            records=records,
            request_id=request_id_ctx.get(),
        )
