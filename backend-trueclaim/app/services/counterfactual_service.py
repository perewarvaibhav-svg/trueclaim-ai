"""Service for Counterfactual Return Investigation (Module E)."""

from datetime import datetime, timezone
import uuid

from app.core.exceptions import DataValidationError, PredictionNotFoundError
from app.core.logging import request_id_ctx
from app.db.models import CounterfactualResultModel
from app.ml.counterfactual import COUNTERFACTUAL_DISCLAIMER, CounterfactualAnalyzer
from app.schemas.expansion import CounterfactualAnalyzeRequest, CounterfactualAnalyzeResponse
from app.schemas.return_data import ReturnAnalysisPayload
from app.services.persistence import PredictionAndIntegrationRepository


class CounterfactualService:
    """Runs and persists hypothetical counterfactual simulations without altering real evidence."""

    def __init__(
        self,
        repository: PredictionAndIntegrationRepository,
        analyzer: CounterfactualAnalyzer,
    ) -> None:
        self._repository = repository
        self._analyzer = analyzer

    def simulate(
        self,
        organization_id: str,
        request: CounterfactualAnalyzeRequest,
    ) -> CounterfactualAnalyzeResponse:
        base_payload: ReturnAnalysisPayload | None = request.payload
        resolved_pred_id = request.prediction_id

        if base_payload is None and request.prediction_id is not None:
            pred_row = self._repository.get_prediction_record_for_org(
                request.prediction_id, organization_id
            )
            if pred_row is None:
                raise PredictionNotFoundError(
                    f"Prediction '{request.prediction_id}' was not found for organization '{organization_id}'."
                )
            raw_req = pred_row.get("request_payload")
            if not raw_req:
                raise DataValidationError(
                    "Stored prediction does not have original request_payload for counterfactual simulation; supply 'payload' explicitly."
                )
            base_payload = ReturnAnalysisPayload(**raw_req)

        assert base_payload is not None
        result = self._analyzer.analyze(base_payload=base_payload, scenarios=request.scenarios)

        cf_id = f"cf_{uuid.uuid4().hex[:16]}"
        now = datetime.now(timezone.utc)

        if request.persist_result:
            self._repository.save_counterfactual_result(
                CounterfactualResultModel(
                    id=cf_id,
                    organization_id=organization_id,
                    prediction_id=resolved_pred_id,
                    return_id=base_payload.return_request.return_id,
                    is_counterfactual=True,
                    hypothetical_disclaimer=COUNTERFACTUAL_DISCLAIMER,
                    counterfactual_status=result["counterfactual_status"].value,
                    baseline_predicted_class=(
                        result["baseline_predicted_class"].value
                        if result["baseline_predicted_class"]
                        else None
                    ),
                    baseline_recommended_action=result["baseline_recommended_action"],
                    baseline_expected_cost=result["baseline_expected_cost"],
                    baseline_probabilities=(
                        result["baseline_probabilities"].as_dict()
                        if result["baseline_probabilities"]
                        else None
                    ),
                    scenarios=[s.model_dump(mode="json") for s in result["scenarios"]],
                    created_at=now,
                )
            )

        return CounterfactualAnalyzeResponse(
            counterfactual_id=cf_id,
            return_id=base_payload.return_request.return_id,
            prediction_id=resolved_pred_id,
            is_counterfactual=True,
            hypothetical_disclaimer=COUNTERFACTUAL_DISCLAIMER,
            counterfactual_status=result["counterfactual_status"],
            baseline_predicted_class=result["baseline_predicted_class"],
            baseline_recommended_action=result["baseline_recommended_action"],
            baseline_expected_cost=result["baseline_expected_cost"],
            baseline_probabilities=result["baseline_probabilities"],
            scenarios=result["scenarios"],
            influential_factors=result["influential_factors"],
            created_at=now,
            request_id=request_id_ctx.get(),
        )
