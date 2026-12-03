"""Domain constants and enumerations for the TrueClaim backend."""

from enum import Enum


class ReturnClass(str, Enum):
    """Four-class classification labels for e-commerce return intelligence."""

    ABUSIVE = "abusive"
    GENUINE_QUALITY = "genuine_quality"
    GENUINE_FIT = "genuine_fit"
    GENUINE_WRONG_ITEM = "genuine_wrong_item"


RETURN_CLASSES: tuple[str, ...] = tuple(c.value for c in ReturnClass)


class DecisionAction(str, Enum):
    """Allowed decision-engine actions.

    Note: Automated rejection is explicitly prohibited by policy.
    """

    AUTO_APPROVE = "auto_approve"
    INSPECT = "inspect"
    ESCALATE = "escalate"


DECISION_ACTIONS: tuple[str, ...] = tuple(a.value for a in DecisionAction)


class RuntimeMode(str, Enum):
    """Application runtime modes."""

    PRODUCTION = "production"
    MOCK_DEVELOPMENT = "mock_development"


class PredictionStatus(str, Enum):
    """Explicit prediction provenance and model readiness status."""

    TRAINED = "trained"
    MODEL_NOT_TRAINED = "model_not_trained"
    MOCK_DEVELOPMENT = "mock_development"


class ModelStatus(str, Enum):
    """Explicit ML model readiness status."""

    TRAINED = "trained"
    MODEL_NOT_TRAINED = "model_not_trained"


class NLPStatus(str, Enum):
    """Explicit NLP pipeline readiness status."""

    LOADED = "loaded"
    MODEL_NOT_LOADED = "model_not_loaded"
    MOCK_DEVELOPMENT = "mock_development"


class ExplanationStatus(str, Enum):
    """Explicit SHAP explainability status."""

    SHAP_COMPUTED = "shap_computed"
    MODEL_NOT_TRAINED = "model_not_trained"
    MOCK_DEVELOPMENT = "mock_development"


HUMAN_REVIEW_POLICY_NOTE = (
    "Predictions are probabilistic risk indicators, not proof of abuse. "
    "TrueClaim never automatically rejects customers; human review is preserved."
)
