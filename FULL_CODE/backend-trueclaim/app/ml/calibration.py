"""Module 7: Probability calibration and multi-signal risk fusion."""

from dataclasses import dataclass
from typing import Any

import joblib
import numpy as np

from app.core.config import Settings
from app.core.constants import RETURN_CLASSES
from app.core.logging import get_logger
from app.features.behavioural import BehaviouralAnalysisResult
from app.schemas.common import ClassProbabilities
from app.schemas.prediction import NLPFindings


logger = get_logger(__name__)


@dataclass(frozen=True)
class CalibrationFusionResult:
    """Calibrated & fused class probabilities plus overall confidence."""

    class_probabilities: ClassProbabilities
    confidence: float
    calibration_method: str
    fusion_applied: bool


class ProbabilityCalibratorAndRiskFuser:
    """Applies optional sklearn probability calibration and fuses ML, NLP, and behavioural priors."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._calibrator: Any = None
        self._calibration_method: str = "none"
        self._load_calibrator()

    def _load_calibrator(self) -> None:
        path = self._settings.calibrator_path
        if not path.exists():
            self._calibrator = None
            self._calibration_method = "none"
            return

        try:
            self._calibrator = joblib.load(path)
            if isinstance(self._calibrator, dict):
                self._calibration_method = str(
                    self._calibrator.get("method", "catboost_multiclass_calibrated")
                )
            else:
                self._calibration_method = type(self._calibrator).__name__
            logger.info("Loaded probability calibrator %s from %s", self._calibration_method, path)
        except Exception as exc:
            self._calibrator = None
            self._calibration_method = "none"
            logger.warning("Failed to load calibrator at %s: %s", path, exc)

    @property
    def calibrator_exists(self) -> bool:
        return self._calibrator is not None

    @property
    def calibration_method(self) -> str:
        return self._calibration_method

    def calibrate_and_fuse(
        self,
        ml_probabilities: ClassProbabilities | None,
        nlp_findings: NLPFindings,
        behavioural: BehaviouralAnalysisResult,
    ) -> CalibrationFusionResult | None:
        """Calibrate ML probabilities and fuse with NLP and behavioural risk signals.

        Returns None when ml_probabilities is None (model_not_trained), ensuring
        predictions are never fabricated.
        """
        if ml_probabilities is None:
            return None

        ml_vec = np.array(
            [getattr(ml_probabilities, cls) for cls in RETURN_CLASSES],
            dtype=np.float64,
        )

        # Optional sklearn calibrator transform (or direct calibrated CatBoost passthrough)
        cal_method = self._calibration_method
        if isinstance(self._calibrator, dict) and self._calibrator.get("method") == "catboost_multiclass_calibrated":
            ml_vec = self._normalize(ml_vec)
            prob_dict = {cls: round(float(ml_vec[i]), 6) for i, cls in enumerate(RETURN_CLASSES)}
            residual = 1.0 - sum(prob_dict.values())
            top_key = max(prob_dict.items(), key=lambda x: x[1])[0]
            prob_dict[top_key] = round(prob_dict[top_key] + residual, 6)
            calibrated_probs = ClassProbabilities(**prob_dict)
            _, top_prob = calibrated_probs.top_class()
            return CalibrationFusionResult(
                class_probabilities=calibrated_probs,
                confidence=round(float(top_prob), 6),
                calibration_method=cal_method,
                fusion_applied=False,
            )

        if self._calibrator is not None and hasattr(self._calibrator, "predict_proba"):
            calibrated = np.asarray(self._calibrator.predict_proba(ml_vec.reshape(1, -1))[0], dtype=np.float64)
            ml_vec = np.clip(calibrated, 0.0, 1.0)
        else:
            cal_method = "identity_normalized"

        ml_vec = self._normalize(ml_vec)

        # Gather available auxiliary signals for risk fusion
        weighted_components: list[tuple[float, np.ndarray]] = [
            (self._settings.risk_fusion_ml_weight, ml_vec)
        ]

        if nlp_findings.class_signal_scores is not None:
            nlp_vec = np.array(
                [getattr(nlp_findings.class_signal_scores, cls) for cls in RETURN_CLASSES],
                dtype=np.float64,
            )
            weighted_components.append(
                (self._settings.risk_fusion_nlp_weight, self._normalize(nlp_vec))
            )

        beh_vec = np.array(
            [behavioural.behavioural_class_priors[cls] for cls in RETURN_CLASSES],
            dtype=np.float64,
        )
        weighted_components.append(
            (self._settings.risk_fusion_behavioural_weight, self._normalize(beh_vec))
        )

        total_weight = sum(w for w, _ in weighted_components)
        if total_weight <= 0.0:
            fused = ml_vec
            fusion_applied = False
        else:
            fused = sum(w * vec for w, vec in weighted_components) / total_weight
            fused = self._normalize(fused)
            fusion_applied = len(weighted_components) > 1

        prob_dict = {cls: round(float(fused[i]), 6) for i, cls in enumerate(RETURN_CLASSES)}
        residual = 1.0 - sum(prob_dict.values())
        top_key = max(prob_dict.items(), key=lambda x: x[1])[0]
        prob_dict[top_key] = round(prob_dict[top_key] + residual, 6)

        calibrated_probs = ClassProbabilities(**prob_dict)
        _, top_prob = calibrated_probs.top_class()

        return CalibrationFusionResult(
            class_probabilities=calibrated_probs,
            confidence=round(float(top_prob), 6),
            calibration_method=cal_method,
            fusion_applied=fusion_applied,
        )

    @staticmethod
    def _normalize(vec: np.ndarray) -> np.ndarray:
        clipped = np.clip(vec, 0.0, None)
        total = float(clipped.sum())
        if total <= 0.0:
            return np.full(len(RETURN_CLASSES), 1.0 / len(RETURN_CLASSES), dtype=np.float64)
        return clipped / total
