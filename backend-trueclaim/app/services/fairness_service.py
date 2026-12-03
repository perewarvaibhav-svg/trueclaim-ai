"""Service for Fairness & False-Positive Intelligence (Module C)."""

from datetime import datetime, timezone
import uuid

from app.core.exceptions import PredictionNotFoundError
from app.core.logging import request_id_ctx
from app.db.models import DecisionAuditHistoryModel, FairnessOutcomeModel
from app.ml.fairness import FairnessIntelligenceAnalyzer
from app.schemas.expansion import (
    FairnessOutcomeCreateRequest,
    FairnessOutcomePublic,
    FairnessReportResponse,
)
from app.services.persistence import PredictionAndIntegrationRepository


class FairnessService:
    """Records verified human-review outcomes and computes segmented fairness metrics."""

    def __init__(
        self,
        repository: PredictionAndIntegrationRepository,
        analyzer: FairnessIntelligenceAnalyzer,
    ) -> None:
        self._repository = repository
        self._analyzer = analyzer

    def record_outcome(
        self,
        organization_id: str,
        request: FairnessOutcomeCreateRequest,
    ) -> FairnessOutcomePublic:
        pred_row = self._repository.get_prediction_record_for_org(
            request.prediction_id, organization_id
        )
        if pred_row is None:
            raise PredictionNotFoundError(
                f"Prediction '{request.prediction_id}' was not found for organization '{organization_id}'."
            )

        predicted_class = pred_row.get("predicted_class")
        recommended_action = pred_row.get("recommended_action")
        probs = pred_row.get("class_probabilities") or {}
        abuse_prob = float(probs["abusive"]) if isinstance(probs, dict) and probs.get("abusive") is not None else None
        return_id = str(pred_row.get("return_id", "unknown"))

        flagged_suspicious = predicted_class == "abusive" or recommended_action == "escalate"
        is_false_positive = flagged_suspicious and request.actual_outcome != "abusive"

        now = datetime.now(timezone.utc)
        model = FairnessOutcomeModel(
            id=f"fout_{uuid.uuid4().hex[:16]}",
            organization_id=organization_id,
            prediction_id=request.prediction_id,
            return_id=return_id,
            predicted_class=predicted_class,
            recommended_action=recommended_action,
            predicted_abuse_probability=abuse_prob,
            actual_outcome=request.actual_outcome,
            customer_segment=request.customer_segment,
            return_category=request.return_category,
            return_channel=request.return_channel,
            language=request.language,
            reviewer_id=request.reviewer_id,
            notes=request.notes,
            is_false_positive=is_false_positive,
            is_synthetic=request.is_synthetic,
            reviewed_at=now,
        )
        self._repository.save_fairness_outcome(model)
        self._repository.append_decision_history(
            DecisionAuditHistoryModel(
                id=f"dhist_{uuid.uuid4().hex[:16]}",
                organization_id=organization_id,
                return_id=return_id,
                prediction_id=request.prediction_id,
                event_type="fairness_outcome_recorded",
                actor_id=request.reviewer_id,
                previous_action=recommended_action,
                rationale=(
                    f"Human reviewer recorded actual outcome '{request.actual_outcome}' "
                    f"(false_positive={is_false_positive})."
                ),
                details={"outcome_id": model.id, "is_synthetic": request.is_synthetic},
                created_at=now,
            )
        )
        return FairnessOutcomePublic(**model.model_dump(), request_id=request_id_ctx.get())

    def get_report(self, organization_id: str) -> FairnessReportResponse:
        outcomes = self._repository.list_fairness_outcomes(organization_id)
        return self._analyzer.compute_report(
            organization_id=organization_id,
            outcomes=outcomes,
            request_id=request_id_ctx.get(),
        )
