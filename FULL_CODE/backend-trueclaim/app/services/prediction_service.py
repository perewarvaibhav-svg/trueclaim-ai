"""Orchestration service for end-to-end return prediction analysis."""

from datetime import datetime, timezone

from app.core.config import Settings
from app.core.constants import HUMAN_REVIEW_POLICY_NOTE, NLPStatus, PredictionStatus, ReturnClass
from app.core.exceptions import PredictionNotFoundError
from app.core.logging import get_logger, request_id_ctx
from app.db.models import DecisionAuditHistoryModel, ReturnPredictionRecord
from app.decision_engine.engine import CostSensitiveDecisionEngine
from app.explainability.shap_explainer import ReturnShapExplainer
from app.features.behavioural import CustomerBehaviouralAnalyzer
from app.features.engineering import StructuredFeatureEngineer
from app.features.preprocessing import ReturnPreprocessor
from app.ml.calibration import ProbabilityCalibratorAndRiskFuser
from app.ml.classifier import CatBoostReturnClassifier
from app.nlp.analyzer import MultilingualReturnNLPAnalyzer
from app.schemas.prediction import (
    BatchPredictionItemResult,
    BatchPredictionRequest,
    BatchPredictionResponse,
    PredictionAnalyzeRequest,
    PredictionAnalyzeResponse,
    RiskIndicator,
)
from app.services.persistence import PredictionAndIntegrationRepository
from app.utils.ids import generate_prediction_id


logger = get_logger(__name__)


class PredictionService:
    """Coordinates preprocessing, NLP, behavioural analysis, ML, calibration, SHAP, and decisioning."""

    def __init__(
        self,
        settings: Settings,
        preprocessor: ReturnPreprocessor,
        behavioural_analyzer: CustomerBehaviouralAnalyzer,
        nlp_analyzer: MultilingualReturnNLPAnalyzer,
        feature_engineer: StructuredFeatureEngineer,
        classifier: CatBoostReturnClassifier,
        calibrator: ProbabilityCalibratorAndRiskFuser,
        shap_explainer: ReturnShapExplainer,
        decision_engine: CostSensitiveDecisionEngine,
        repository: PredictionAndIntegrationRepository,
    ) -> None:
        self._settings = settings
        self._preprocessor = preprocessor
        self._behavioural = behavioural_analyzer
        self._nlp = nlp_analyzer
        self._feature_engineer = feature_engineer
        self._classifier = classifier
        self._calibrator = calibrator
        self._shap = shap_explainer
        self._decision_engine = decision_engine
        self._repository = repository

    def analyze(
        self,
        request: PredictionAnalyzeRequest,
        organization_id: str | None = None,
    ) -> PredictionAnalyzeResponse:
        """Run full pipeline for a single return analysis request."""
        prediction_id = generate_prediction_id()
        req_id = request_id_ctx.get()

        # 1. Data validation & preprocessing
        record = self._preprocessor.preprocess(request)

        # 2. Customer behavioural analysis
        behavioural = self._behavioural.analyze(record)

        # 3. Multilingual NLP analysis (enriched by fitted R2 TF-IDF+LogReg when trained artifacts exist)
        nlp_findings = self._nlp.analyze(record)
        if (
            self._classifier.is_trained
            and nlp_findings.nlp_status == NLPStatus.MODEL_NOT_LOADED
            and self._feature_engineer.has_nlp_artifacts
        ):
            text_probs = self._feature_engineer.predict_text_probabilities(record.reason_text_clean)
            if text_probs is not None:
                top_theme, _ = text_probs.top_class()
                nlp_findings = nlp_findings.model_copy(
                    update={
                        "nlp_status": NLPStatus.LOADED,
                        "is_mock": False,
                        "model_name": "tfidf-word-char-logreg-r2",
                        "inferred_reason_theme": top_theme,
                        "reason_code_consistency": self._nlp._assess_reason_consistency(
                            record.reason_code, top_theme
                        ),
                        "nlp_risk_score": round(text_probs.abusive, 6),
                        "class_signal_scores": text_probs,
                        "notes": "Computed via trained multilingual English/Hinglish/Hindi TF-IDF + LogisticRegression model.",
                    }
                )

        # 4. Structured feature engineering
        engineered = self._feature_engineer.build_features(record, behavioural, nlp_findings)

        # 5. CatBoost classification (returns explicit untrained status if artifacts absent)
        model_result = self._classifier.predict(engineered)

        # 6. Probability calibration and multi-signal risk fusion
        calibration_result = self._calibrator.calibrate_and_fuse(
            ml_probabilities=model_result.probabilities,
            nlp_findings=nlp_findings,
            behavioural=behavioural,
        )

        final_probs = calibration_result.class_probabilities if calibration_result else None
        confidence = calibration_result.confidence if calibration_result else None
        predicted_class: ReturnClass | None = None
        if final_probs is not None:
            top_cls_str, _ = final_probs.top_class()
            predicted_class = ReturnClass(top_cls_str)

        # 7. SHAP explainability
        shap_explanations = self._shap.explain(
            features=engineered,
            target_class=predicted_class or ReturnClass.ABUSIVE,
        )

        # 8. Cost-sensitive decision evaluation
        decision = self._decision_engine.evaluate(
            class_probabilities=final_probs,
            prediction_status=model_result.status,
            confidence=confidence,
        )

        # Combine risk indicators cleanly
        risk_indicators: list[RiskIndicator] = list(behavioural.indicators)
        for warning in record.validation_warnings:
            risk_indicators.append(
                RiskIndicator(
                    code=warning.upper(),
                    category="validation",
                    severity="low",
                    description=f"Preprocessing consistency flag: {warning}",
                    value=True,
                )
            )
        if model_result.status == PredictionStatus.MODEL_NOT_TRAINED:
            risk_indicators.append(
                RiskIndicator(
                    code="MODEL_NOT_TRAINED",
                    category="system",
                    severity="high",
                    description="Trained ML model artifacts are absent; manual human review required.",
                    value=True,
                )
            )

        now = datetime.now(timezone.utc)
        response = PredictionAnalyzeResponse(
            prediction_id=prediction_id,
            model_version=model_result.model_version,
            prediction_status=model_result.status,
            is_mock=model_result.is_mock,
            predicted_class=predicted_class,
            class_probabilities=final_probs,
            confidence=confidence,
            risk_indicators=risk_indicators,
            nlp_findings=nlp_findings,
            shap_explanations=shap_explanations,
            recommended_action=decision.recommended_action,
            expected_cost=decision.expected_cost,
            action_expected_costs=decision.action_expected_costs,
            decision_engine_version=decision.decision_engine_version,
            human_review_required=decision.human_review_required,
            policy_note=HUMAN_REVIEW_POLICY_NOTE,
            status_message=model_result.message,
            request_id=req_id,
            analyzed_at=now,
            metadata=request.metadata.model_dump() if request.metadata else None,
        )

        should_persist = request.metadata.persist_result if request.metadata else True
        if should_persist:
            record_to_store = ReturnPredictionRecord(
                prediction_id=prediction_id,
                return_id=record.return_id,
                customer_id=record.customer_id,
                order_id=record.order_id,
                order_item_id=record.order_item_id,
                product_id=record.product_id,
                organization_id=organization_id,
                model_version=response.model_version,
                prediction_status=response.prediction_status.value,
                predicted_class=response.predicted_class.value if response.predicted_class else None,
                class_probabilities=(
                    response.class_probabilities.as_dict()
                    if response.class_probabilities
                    else None
                ),
                confidence=response.confidence,
                recommended_action=(
                    response.recommended_action.value if response.recommended_action else None
                ),
                expected_cost=response.expected_cost,
                human_review_required=response.human_review_required,
                nlp_findings=response.nlp_findings.model_dump(mode="json"),
                request_payload=request.model_dump(mode="json"),
                response_payload=response.model_dump(mode="json"),
                created_at=now,
            )
            self._repository.save_prediction(record_to_store)
            if organization_id:
                import uuid

                self._repository.append_decision_history(
                    DecisionAuditHistoryModel(
                        id=f"dhist_{uuid.uuid4().hex[:16]}",
                        organization_id=organization_id,
                        return_id=record.return_id,
                        prediction_id=prediction_id,
                        event_type="ai_prediction",
                        actor_id="returniq_ai_pipeline",
                        new_action=(
                            response.recommended_action.value
                            if response.recommended_action
                            else None
                        ),
                        rationale=decision.rationale,
                        details={
                            "prediction_status": response.prediction_status.value,
                            "predicted_class": (
                                response.predicted_class.value
                                if response.predicted_class
                                else None
                            ),
                            "human_review_required": response.human_review_required,
                        },
                        created_at=now,
                    )
                )

        logger.info(
            "Analyzed return %s -> prediction_id=%s status=%s action=%s",
            record.return_id,
            prediction_id,
            response.prediction_status.value,
            response.recommended_action.value if response.recommended_action else "none",
        )
        return response

    def analyze_batch(
        self,
        request: BatchPredictionRequest,
        organization_id: str | None = None,
    ) -> BatchPredictionResponse:
        """Analyze a batch of return payloads with per-item fault isolation."""
        if len(request.items) > self._settings.max_batch_size:
            from app.core.exceptions import DataValidationError

            raise DataValidationError(
                f"Batch size {len(request.items)} exceeds maximum allowed ({self._settings.max_batch_size})."
            )

        results: list[BatchPredictionItemResult] = []
        succeeded = 0
        failed = 0

        for idx, item in enumerate(request.items):
            try:
                pred = self.analyze(item, organization_id=organization_id)
                results.append(
                    BatchPredictionItemResult(
                        index=idx,
                        return_id=item.return_request.return_id,
                        status="succeeded",
                        prediction=pred,
                    )
                )
                succeeded += 1
            except Exception as exc:
                failed += 1
                results.append(
                    BatchPredictionItemResult(
                        index=idx,
                        return_id=item.return_request.return_id,
                        status="failed",
                        error=str(exc),
                    )
                )

        overall_status = (
            PredictionStatus.TRAINED
            if self._classifier.is_trained
            else (
                PredictionStatus.MOCK_DEVELOPMENT
                if self._settings.is_mock_mode
                else PredictionStatus.MODEL_NOT_TRAINED
            )
        )

        return BatchPredictionResponse(
            batch_id=f"batch_{generate_prediction_id().split('_', 1)[1]}",
            total_items=len(request.items),
            succeeded=succeeded,
            failed=failed,
            prediction_status=overall_status,
            results=results,
            processed_at=datetime.now(timezone.utc),
        )

    def get_prediction(
        self, prediction_id: str, organization_id: str | None = None
    ) -> PredictionAnalyzeResponse:
        """Fetch a persisted prediction response by ID, enforcing org scope when provided."""
        if organization_id is not None:
            row = self._repository.get_prediction_record_for_org(prediction_id, organization_id)
        else:
            row = self._repository.get_prediction(prediction_id)
        if row is None:
            raise PredictionNotFoundError(
                f"Prediction '{prediction_id}' was not found.",
                details={"prediction_id": prediction_id},
            )
        payload = row.get("response_payload") or row
        return PredictionAnalyzeResponse(**payload)
