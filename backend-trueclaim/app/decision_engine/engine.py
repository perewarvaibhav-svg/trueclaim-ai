"""Module 9: Cost-sensitive expected-cost minimisation decision engine."""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.constants import (
    DECISION_ACTIONS,
    HUMAN_REVIEW_POLICY_NOTE,
    RETURN_CLASSES,
    DecisionAction,
    PredictionStatus,
    ReturnClass,
)
from app.core.exceptions import ConfigurationError
from app.core.logging import get_logger
from app.schemas.common import ClassProbabilities
from app.schemas.decision import ActionCostBreakdown, DecisionEvaluationResult


logger = get_logger(__name__)


@dataclass(frozen=True)
class LoadedCostMatrix:
    """Validated retailer cost matrix loaded strictly from configuration."""

    version: str
    currency: str
    matrix: dict[DecisionAction, dict[ReturnClass, float]]


class CostSensitiveDecisionEngine:
    """Computes EC(action) = sum_c P(c | input) * Cost(action, c) and selects min-cost action.

    Cost matrices must be explicitly configured; arbitrary fallback costs are never invented.
    Automated rejection is never supported; human review is preserved for risk signals.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cost_matrix = self._load_cost_matrix(settings.cost_matrix_path)

    @property
    def cost_matrix_loaded(self) -> bool:
        return self._cost_matrix is not None

    @property
    def cost_matrix_version(self) -> str:
        return self._cost_matrix.version

    @property
    def currency(self) -> str:
        return self._cost_matrix.currency

    @staticmethod
    def _load_cost_matrix(path: Path) -> LoadedCostMatrix:
        if not path.exists():
            raise ConfigurationError(
                f"Retailer cost matrix configuration file not found at '{path}'.",
                details={"cost_matrix_path": str(path)},
            )

        try:
            raw_text = path.read_text(encoding="utf-8")
            if path.suffix.lower() in (".yaml", ".yml"):
                try:
                    import yaml  # type: ignore

                    data = yaml.safe_load(raw_text)
                except ImportError as exc:
                    raise ConfigurationError(
                        "PyYAML is required to load YAML cost matrix files."
                    ) from exc
            else:
                data = json.loads(raw_text)
        except ConfigurationError:
            raise
        except Exception as exc:
            raise ConfigurationError(
                f"Failed to parse cost matrix file '{path}': {exc}"
            ) from exc

        if not isinstance(data, dict) or "matrix" not in data:
            raise ConfigurationError(
                f"Cost matrix file '{path}' must be a mapping containing a 'matrix' key."
            )

        raw_matrix = data["matrix"]
        validated: dict[DecisionAction, dict[ReturnClass, float]] = {}

        for action_str in DECISION_ACTIONS:
            if action_str not in raw_matrix or not isinstance(raw_matrix[action_str], dict):
                raise ConfigurationError(
                    f"Cost matrix missing required action '{action_str}'."
                )
            action_enum = DecisionAction(action_str)
            validated[action_enum] = {}
            for cls_str in RETURN_CLASSES:
                if cls_str not in raw_matrix[action_str]:
                    raise ConfigurationError(
                        f"Cost matrix action '{action_str}' missing class '{cls_str}'."
                    )
                cost_val = float(raw_matrix[action_str][cls_str])
                if cost_val < 0.0:
                    raise ConfigurationError(
                        f"Cost matrix value for ({action_str}, {cls_str}) must be non-negative."
                    )
                validated[action_enum][ReturnClass(cls_str)] = cost_val

        return LoadedCostMatrix(
            version=str(data.get("version", "1.0.0")),
            currency=str(data.get("currency", "USD")),
            matrix=validated,
        )

    def evaluate(
        self,
        class_probabilities: ClassProbabilities | None,
        prediction_status: PredictionStatus,
        confidence: float | None = None,
        cost_matrix_override: dict[DecisionAction, dict[ReturnClass, float]] | None = None,
    ) -> DecisionEvaluationResult:
        """Select optimal action minimizing expected cost while preserving human review."""
        if class_probabilities is None:
            return DecisionEvaluationResult(
                recommended_action=None,
                expected_cost=None,
                action_expected_costs=[],
                decision_engine_version=self._settings.decision_engine_version,
                cost_matrix_version=self._cost_matrix.version,
                currency=self._cost_matrix.currency,
                human_review_required=True,
                policy_note=HUMAN_REVIEW_POLICY_NOTE,
                rationale=(
                    "Expected-cost decision cannot be computed because the ML model is not trained. "
                    "Preserving mandatory human review."
                ),
            )

        active_matrix = cost_matrix_override or self._cost_matrix.matrix
        probs_dict = class_probabilities.as_dict()

        breakdowns: list[ActionCostBreakdown] = []
        for action in DecisionAction:
            ec = sum(
                probs_dict[cls.value] * float(active_matrix[action][cls])
                for cls in ReturnClass
            )
            breakdowns.append(
                ActionCostBreakdown(action=action, expected_cost=round(float(ec), 4))
            )

        # Deterministic tie-breaking: inspect > escalate > auto_approve if exact float tie
        tie_priority = {
            DecisionAction.INSPECT: 0,
            DecisionAction.ESCALATE: 1,
            DecisionAction.AUTO_APPROVE: 2,
        }
        best = min(
            breakdowns,
            key=lambda item: (item.expected_cost, tie_priority[item.action]),
        )

        top_cls, top_prob = class_probabilities.top_class()
        effective_confidence = confidence if confidence is not None else top_prob

        human_review_required = self._requires_human_review(
            recommended_action=best.action,
            prediction_status=prediction_status,
            abusive_probability=class_probabilities.abusive,
            confidence=effective_confidence,
        )

        rationale = (
            f"Selected '{best.action.value}' minimizing expected cost "
            f"({best.expected_cost:.4f} {self._cost_matrix.currency}) given top class "
            f"'{top_cls}' ({top_prob:.2%})."
        )
        if prediction_status != PredictionStatus.TRAINED:
            rationale += " Non-trained/mock prediction requires human review."

        return DecisionEvaluationResult(
            recommended_action=best.action,
            expected_cost=best.expected_cost,
            action_expected_costs=breakdowns,
            decision_engine_version=self._settings.decision_engine_version,
            cost_matrix_version=(
                "custom_override" if cost_matrix_override else self._cost_matrix.version
            ),
            currency=self._cost_matrix.currency,
            human_review_required=human_review_required,
            policy_note=HUMAN_REVIEW_POLICY_NOTE,
            rationale=rationale,
        )

    def _requires_human_review(
        self,
        recommended_action: DecisionAction,
        prediction_status: PredictionStatus,
        abusive_probability: float,
        confidence: float,
    ) -> bool:
        if prediction_status != PredictionStatus.TRAINED:
            return True
        if recommended_action != DecisionAction.AUTO_APPROVE:
            return True
        if abusive_probability >= self._settings.require_human_review_above_abuse_prob:
            return True
        if confidence < self._settings.require_human_review_below_confidence:
            return True
        return False
