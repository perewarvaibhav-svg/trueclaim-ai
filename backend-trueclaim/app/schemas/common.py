"""Common shared Pydantic v2 schemas (class probabilities, errors, metadata)."""

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import RETURN_CLASSES


class ClassProbabilities(BaseModel):
    """Calibrated probabilities over the four TrueClaim return classes."""

    model_config = ConfigDict(extra="forbid")

    abusive: float = Field(..., ge=0.0, le=1.0, description="Probability of abusive return behavior.")
    genuine_quality: float = Field(
        ..., ge=0.0, le=1.0, description="Probability of genuine product quality defect."
    )
    genuine_fit: float = Field(
        ..., ge=0.0, le=1.0, description="Probability of genuine sizing/fit mismatch."
    )
    genuine_wrong_item: float = Field(
        ..., ge=0.0, le=1.0, description="Probability of genuine wrong item fulfilled/shipped."
    )

    @model_validator(mode="after")
    def validate_probability_sum(self) -> "ClassProbabilities":
        total = (
            self.abusive
            + self.genuine_quality
            + self.genuine_fit
            + self.genuine_wrong_item
        )
        if not math.isclose(total, 1.0, rel_tol=1e-4, abs_tol=1e-3):
            raise ValueError(
                f"Class probabilities must sum to 1.0 (got {total:.6f})."
            )
        return self

    def as_dict(self) -> dict[str, float]:
        """Return mapping ordered by RETURN_CLASSES."""
        return {cls: float(getattr(self, cls)) for cls in RETURN_CLASSES}

    def top_class(self) -> tuple[str, float]:
        """Return (class_name, probability) with highest probability."""
        mapping = self.as_dict()
        best = max(mapping.items(), key=lambda item: item[1])
        return best[0], best[1]


class ErrorDetail(BaseModel):
    """Structured error detail payload."""

    code: str
    message: str
    details: Any = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    """Standard API error envelope."""

    error: ErrorDetail
