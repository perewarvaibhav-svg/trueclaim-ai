"""Module 3: CatBoost-based four-class return classifier and artifact manager."""

from dataclasses import dataclass
from datetime import datetime
import json
from typing import Any

from app.core.config import Settings
from app.core.constants import ModelStatus, PredictionStatus, RETURN_CLASSES
from app.core.logging import get_logger
from app.features.engineering import CATEGORICAL_FEATURES, FEATURE_COLUMNS, EngineeredFeatures
from app.schemas.common import ClassProbabilities


logger = get_logger(__name__)


@dataclass(frozen=True)
class ModelPredictionResult:
    """Raw output from the CatBoost classifier or explicit untrained/mock status."""

    status: PredictionStatus
    is_mock: bool
    model_version: str
    probabilities: ClassProbabilities | None
    message: str | None = None


class CatBoostReturnClassifier:
    """Manages CatBoost model artifact loading and four-class inference.

    Explicitly avoids fabricating model metrics or predictions when trained
    artifacts do not exist.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model: Any = None
        self._metadata: dict[str, Any] = {}
        self._status: ModelStatus = ModelStatus.MODEL_NOT_TRAINED
        self._load_artifacts()

    def _load_artifacts(self) -> None:
        model_path = self._settings.catboost_model_path
        meta_path = self._settings.model_metadata_path

        if not model_path.exists():
            self._model = None
            self._metadata = {}
            self._status = ModelStatus.MODEL_NOT_TRAINED
            logger.info(
                "CatBoost artifact not found at %s; model_status=%s",
                model_path,
                self._status.value,
            )
            return

        try:
            from catboost import CatBoostClassifier

            clf = CatBoostClassifier()
            clf.load_model(str(model_path))
            self._model = clf

            if meta_path.exists():
                self._metadata = json.loads(meta_path.read_text(encoding="utf-8"))
            else:
                self._metadata = {}

            self._status = ModelStatus.TRAINED
            logger.info(
                "Loaded CatBoost model artifact from %s (version=%s)",
                model_path,
                self.model_version,
            )
        except Exception as exc:
            self._model = None
            self._metadata = {}
            self._status = ModelStatus.MODEL_NOT_TRAINED
            logger.error("Failed to load CatBoost model artifact at %s: %s", model_path, exc)

    @property
    def is_trained(self) -> bool:
        return self._status == ModelStatus.TRAINED and self._model is not None

    @property
    def status(self) -> ModelStatus:
        return self._status

    @property
    def model(self) -> Any:
        return self._model

    @property
    def model_version(self) -> str:
        if self.is_trained:
            return str(self._metadata.get("model_version", "catboost-trained-unknown"))
        return self._settings.model_version_fallback

    @property
    def feature_names(self) -> list[str]:
        meta_features = self._metadata.get("feature_names")
        if isinstance(meta_features, list) and meta_features:
            return [str(f) for f in meta_features]
        return list(FEATURE_COLUMNS)

    @property
    def categorical_features(self) -> list[str]:
        meta_cats = self._metadata.get("categorical_features")
        if isinstance(meta_cats, list) and meta_cats:
            return [str(c) for c in meta_cats]
        return list(CATEGORICAL_FEATURES)

    @property
    def evaluation_metrics(self) -> dict[str, Any] | None:
        """Return verified offline evaluation metrics from artifact metadata, or None."""
        if not self.is_trained:
            return None
        metrics = self._metadata.get("evaluation_metrics")
        return metrics if isinstance(metrics, dict) else None

    @property
    def trained_at(self) -> datetime | None:
        if not self.is_trained:
            return None
        raw = self._metadata.get("trained_at")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(str(raw))
        except ValueError:
            return None

    def predict(self, features: EngineeredFeatures) -> ModelPredictionResult:
        """Run four-class probability prediction or return explicit untrained/mock state."""
        if self.is_trained:
            df = features.dataframe[self.feature_names].copy()
            for col in self.categorical_features:
                if col in df.columns:
                    df[col] = df[col].astype(str)

            raw_probs = self._model.predict_proba(df)[0]
            model_classes = [str(c) for c in getattr(self._model, "classes_", RETURN_CLASSES)]
            prob_map = {cls: 0.0 for cls in RETURN_CLASSES}
            for idx, cls_name in enumerate(model_classes):
                if cls_name in prob_map and idx < len(raw_probs):
                    prob_map[cls_name] = float(raw_probs[idx])

            total = sum(prob_map.values())
            if total > 0:
                prob_map = {k: v / total for k, v in prob_map.items()}
            else:
                prob_map = {k: 1.0 / len(RETURN_CLASSES) for k in RETURN_CLASSES}

            return ModelPredictionResult(
                status=PredictionStatus.TRAINED,
                is_mock=False,
                model_version=self.model_version,
                probabilities=ClassProbabilities(**prob_map),
                message=None,
            )

        if self._settings.is_mock_mode:
            mock_probs = self._mock_development_probabilities(features.feature_dict)
            return ModelPredictionResult(
                status=PredictionStatus.MOCK_DEVELOPMENT,
                is_mock=True,
                model_version=f"{self._settings.model_version_fallback}+mock",
                probabilities=mock_probs,
                message=(
                    "MOCK DEVELOPMENT MODE: Probabilities are deterministic integration-testing "
                    "placeholders, not trained CatBoost predictions."
                ),
            )

        return ModelPredictionResult(
            status=PredictionStatus.MODEL_NOT_TRAINED,
            is_mock=False,
            model_version=self.model_version,
            probabilities=None,
            message=(
                f"Trained CatBoost model artifact not found at '{self._settings.catboost_model_path}'. "
                "Human review is required."
            ),
        )

    @staticmethod
    def _mock_development_probabilities(f: dict[str, Any]) -> ClassProbabilities:
        """Deterministic integration-test probability placeholder (never used in production)."""
        abuse_score = 0.12 + 0.45 * float(f.get("behavioural_risk_score", 0.0))
        if f.get("is_final_sale"):
            abuse_score += 0.12
        if float(f.get("refund_to_item_value_ratio", 1.0)) > 1.1:
            abuse_score += 0.10
        if int(f.get("evidence_photos_count", 0)) == 0 and f.get("claimed_condition") in ("defective", "damaged"):
            abuse_score += 0.08

        quality_score = 0.22
        fit_score = 0.22
        wrong_item_score = 0.20

        reason = str(f.get("reason_code", "")).lower()
        if "defect" in reason or "damag" in reason or "quality" in reason:
            quality_score += 0.38
        elif "size" in reason or "fit" in reason:
            fit_score += 0.38
        elif "wrong" in reason:
            wrong_item_score += 0.38
        else:
            quality_score += 0.10

        if int(f.get("evidence_photos_count", 0)) >= 2:
            quality_score += 0.12
            abuse_score = max(0.05, abuse_score - 0.08)

        raw = {
            "abusive": max(abuse_score, 0.01),
            "genuine_quality": max(quality_score, 0.01),
            "genuine_fit": max(fit_score, 0.01),
            "genuine_wrong_item": max(wrong_item_score, 0.01),
        }
        total = sum(raw.values())
        norm = {k: round(v / total, 6) for k, v in raw.items()}
        residual = 1.0 - sum(norm.values())
        top_key = max(norm.items(), key=lambda x: x[1])[0]
        norm[top_key] = round(norm[top_key] + residual, 6)
        return ClassProbabilities(**norm)
