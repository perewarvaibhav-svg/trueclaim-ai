"""Module E: Counterfactual Return Investigation engine.

Reuses the existing TrueClaim preprocessing, behavioural, NLP, feature engineering,
CatBoost, calibration/fusion, and decision-engine pipeline to simulate hypothetical
what-if scenarios without ever presenting them as actual evidence.
"""

from typing import Any

from app.core.constants import PredictionStatus, ReturnClass
from app.decision_engine.engine import CostSensitiveDecisionEngine
from app.features.behavioural import CustomerBehaviouralAnalyzer
from app.features.engineering import StructuredFeatureEngineer
from app.features.preprocessing import ReturnPreprocessor
from app.ml.calibration import ProbabilityCalibratorAndRiskFuser
from app.ml.classifier import CatBoostReturnClassifier
from app.nlp.analyzer import MultilingualReturnNLPAnalyzer
from app.schemas.common import ClassProbabilities
from app.schemas.expansion import (
    CounterfactualFactorModifications,
    CounterfactualScenarioInput,
    CounterfactualScenarioOutcome,
)
from app.schemas.return_data import ReturnAnalysisPayload


COUNTERFACTUAL_DISCLAIMER = (
    "COUNTERFACTUAL SIMULATION ONLY: Hypothetical what-if scenarios evaluate model sensitivity "
    "to potential evidence or factor changes and must NEVER be treated as actual evidence or proof."
)


class CounterfactualAnalyzer:
    """Runs counterfactual what-if evaluations by reusing the core TrueClaim AI pipeline."""

    def __init__(
        self,
        preprocessor: ReturnPreprocessor,
        behavioural_analyzer: CustomerBehaviouralAnalyzer,
        nlp_analyzer: MultilingualReturnNLPAnalyzer,
        feature_engineer: StructuredFeatureEngineer,
        classifier: CatBoostReturnClassifier,
        calibrator: ProbabilityCalibratorAndRiskFuser,
        decision_engine: CostSensitiveDecisionEngine,
    ) -> None:
        self._preprocessor = preprocessor
        self._behavioural = behavioural_analyzer
        self._nlp = nlp_analyzer
        self._feature_engineer = feature_engineer
        self._classifier = classifier
        self._calibrator = calibrator
        self._decision_engine = decision_engine

    def _evaluate_single_payload(
        self, payload: ReturnAnalysisPayload
    ) -> tuple[
        PredictionStatus,
        ReturnClass | None,
        ClassProbabilities | None,
        str | None,
        float | None,
    ]:
        record = self._preprocessor.preprocess(payload)
        behavioural = self._behavioural.analyze(record)
        nlp_findings = self._nlp.analyze(record)
        engineered = self._feature_engineer.build_features(record, behavioural, nlp_findings)
        model_res = self._classifier.predict(engineered)
        cal_res = self._calibrator.calibrate_and_fuse(
            ml_probabilities=model_res.probabilities,
            nlp_findings=nlp_findings,
            behavioural=behavioural,
        )
        if cal_res is None:
            return model_res.status, None, None, None, None

        top_cls_str, _ = cal_res.class_probabilities.top_class()
        pred_cls = ReturnClass(top_cls_str)
        decision = self._decision_engine.evaluate(
            class_probabilities=cal_res.class_probabilities,
            prediction_status=model_res.status,
            confidence=cal_res.confidence,
        )
        action_val = decision.recommended_action.value if decision.recommended_action else None
        return (
            model_res.status,
            pred_cls,
            cal_res.class_probabilities,
            action_val,
            decision.expected_cost,
        )

    @staticmethod
    def _apply_modifications(
        base_payload: ReturnAnalysisPayload,
        mods: CounterfactualFactorModifications,
    ) -> tuple[ReturnAnalysisPayload, dict[str, Any]]:
        rr_updates: dict[str, Any] = {}
        cust_updates: dict[str, Any] = {}
        item_updates: dict[str, Any] = {}
        applied: dict[str, Any] = {}

        if mods.evidence_photos_count is not None:
            rr_updates["evidence_photos_count"] = mods.evidence_photos_count
            applied["evidence_photos_count"] = mods.evidence_photos_count
        if mods.reason_code is not None:
            rr_updates["reason_code"] = mods.reason_code
            applied["reason_code"] = mods.reason_code
        if mods.reason_text is not None:
            rr_updates["reason_text"] = mods.reason_text
            applied["reason_text"] = mods.reason_text
        if mods.claimed_condition is not None:
            rr_updates["claimed_condition"] = mods.claimed_condition
            applied["claimed_condition"] = mods.claimed_condition
        if mods.refund_method is not None:
            rr_updates["refund_method"] = mods.refund_method
            applied["refund_method"] = mods.refund_method
        if mods.requested_refund_amount is not None:
            rr_updates["requested_refund_amount"] = mods.requested_refund_amount
            applied["requested_refund_amount"] = mods.requested_refund_amount

        if mods.verified_email is not None:
            cust_updates["verified_email"] = mods.verified_email
            applied["verified_email"] = mods.verified_email
        if mods.prior_abusive_flags is not None:
            cust_updates["prior_abusive_flags"] = mods.prior_abusive_flags
            applied["prior_abusive_flags"] = mods.prior_abusive_flags
        if mods.returns_last_30d is not None:
            val = mods.returns_last_30d
            cust_updates["returns_last_30d"] = val
            if val > base_payload.customer.returns_last_90d:
                cust_updates["returns_last_90d"] = val
            if val > base_payload.customer.total_returns_count:
                cust_updates["total_returns_count"] = val
            applied["returns_last_30d"] = val

        if mods.is_final_sale is not None:
            item_updates["is_final_sale"] = mods.is_final_sale
            applied["is_final_sale"] = mods.is_final_sale

        modified = base_payload.model_copy(
            update={
                "return_request": base_payload.return_request.model_copy(update=rr_updates),
                "customer": base_payload.customer.model_copy(update=cust_updates),
                "order_item": base_payload.order_item.model_copy(update=item_updates),
            }
        )
        return modified, applied

    @staticmethod
    def default_scenarios_for(payload: ReturnAnalysisPayload) -> list[CounterfactualScenarioInput]:
        scenarios: list[CounterfactualScenarioInput] = []
        if payload.return_request.evidence_photos_count < 2:
            scenarios.append(
                CounterfactualScenarioInput(
                    scenario_name="with_supporting_product_photos",
                    modifications=CounterfactualFactorModifications(evidence_photos_count=2),
                )
            )
        if payload.return_request.refund_method == "original_payment":
            scenarios.append(
                CounterfactualScenarioInput(
                    scenario_name="with_store_credit_or_exchange",
                    modifications=CounterfactualFactorModifications(refund_method="exchange"),
                )
            )
        if not payload.customer.verified_email:
            scenarios.append(
                CounterfactualScenarioInput(
                    scenario_name="with_verified_customer_email",
                    modifications=CounterfactualFactorModifications(verified_email=True),
                )
            )
        if not scenarios:
            scenarios.append(
                CounterfactualScenarioInput(
                    scenario_name="without_evidence_photos",
                    modifications=CounterfactualFactorModifications(evidence_photos_count=0),
                )
            )
        return scenarios

    def analyze(
        self,
        base_payload: ReturnAnalysisPayload,
        scenarios: list[CounterfactualScenarioInput] | None = None,
    ) -> dict[str, Any]:
        """Run baseline + hypothetical counterfactual scenarios."""
        base_status, base_cls, base_probs, base_action, base_cost = self._evaluate_single_payload(
            base_payload
        )
        chosen_scenarios = scenarios if scenarios else self.default_scenarios_for(base_payload)

        outcomes: list[CounterfactualScenarioOutcome] = []
        influential: list[str] = []

        for sc in chosen_scenarios:
            mod_payload, applied = self._apply_modifications(base_payload, sc.modifications)
            _, sc_cls, sc_probs, sc_action, sc_cost = self._evaluate_single_payload(mod_payload)

            if base_probs is None or sc_probs is None:
                outcomes.append(
                    CounterfactualScenarioOutcome(
                        scenario_name=sc.scenario_name,
                        applied_changes=applied,
                        predicted_class=None,
                        class_probabilities=None,
                        recommended_action=None,
                        expected_cost=None,
                        abusive_probability_delta=None,
                        expected_cost_delta=None,
                        action_changed=False,
                        class_changed=False,
                        explanation=(
                            "Counterfactual probabilities cannot be simulated while ML model is "
                            "untrained in production mode."
                        ),
                    )
                )
                continue

            abuse_delta = round(sc_probs.abusive - base_probs.abusive, 6)
            cost_delta = (
                round(sc_cost - base_cost, 4)
                if sc_cost is not None and base_cost is not None
                else None
            )
            action_changed = sc_action != base_action
            class_changed = sc_cls != base_cls

            if action_changed or abs(abuse_delta) >= 0.03:
                for key in applied:
                    if key not in influential:
                        influential.append(key)

            explanation = (
                f"Hypothetical change {list(applied.keys())} shifted abusive probability by "
                f"{abuse_delta:+.2%}"
                + (
                    f" and changed recommended action from '{base_action}' to '{sc_action}'."
                    if action_changed
                    else f" (recommended action remains '{sc_action}')."
                )
            )

            outcomes.append(
                CounterfactualScenarioOutcome(
                    scenario_name=sc.scenario_name,
                    applied_changes=applied,
                    predicted_class=sc_cls,
                    class_probabilities=sc_probs,
                    recommended_action=sc_action,  # type: ignore[arg-type]
                    expected_cost=sc_cost,
                    abusive_probability_delta=abuse_delta,
                    expected_cost_delta=cost_delta,
                    action_changed=action_changed,
                    class_changed=class_changed,
                    explanation=explanation,
                )
            )

        return {
            "counterfactual_status": base_status,
            "baseline_predicted_class": base_cls,
            "baseline_recommended_action": base_action,
            "baseline_expected_cost": base_cost,
            "baseline_probabilities": base_probs,
            "scenarios": outcomes,
            "influential_factors": influential,
        }
