"""Module 8: TreeSHAP-based explainability for CatBoost return classification."""

from typing import Any

import numpy as np

from app.core.config import Settings
from app.core.constants import ExplanationStatus, RETURN_CLASSES, ReturnClass
from app.core.logging import get_logger
from app.features.engineering import EngineeredFeatures
from app.ml.classifier import CatBoostReturnClassifier
from app.schemas.decision import ShapExplanationsOutput, ShapFeatureContribution
from app.utils.ids import to_python_scalar


logger = get_logger(__name__)


class ReturnShapExplainer:
    """Computes exact TreeSHAP feature attributions for CatBoost predictions."""

    def __init__(self, settings: Settings, classifier: CatBoostReturnClassifier) -> None:
        self._settings = settings
        self._classifier = classifier
        self._explainer: Any = None
        if self._classifier.is_trained:
            self._init_tree_explainer()

    def _init_tree_explainer(self) -> None:
        model = self._classifier.model
        if model is not None and hasattr(model, "get_feature_importance"):
            # CatBoost native C++ TreeSHAP supports categorical features safely without TreeExplainer segfaults
            self._explainer = "catboost_native_shap"
            logger.info("Initialized CatBoost native TreeSHAP explainer.")
            return
        try:
            import shap

            self._explainer = shap.TreeExplainer(model)
            logger.info("Initialized SHAP TreeExplainer for tree model.")
        except Exception as exc:
            self._explainer = None
            logger.warning("Failed to initialize SHAP TreeExplainer: %s", exc)

    def explain(
        self,
        features: EngineeredFeatures,
        target_class: ReturnClass | None = None,
        top_k: int = 8,
    ) -> ShapExplanationsOutput:
        """Generate structured SHAP explanations for a single engineered feature row."""
        resolved_target = target_class or ReturnClass.ABUSIVE

        # Case 1: Trained model + TreeSHAP available
        if self._classifier.is_trained and self._explainer is not None:
            feature_names = self._classifier.feature_names
            cat_cols = [c for c in self._classifier.categorical_features if c in feature_names]
            df = features.dataframe[feature_names].copy()
            for col in cat_cols:
                df[col] = df[col].astype(str)

            model_classes = [
                str(c) for c in getattr(self._classifier.model, "classes_", RETURN_CLASSES)
            ]
            class_idx = (
                model_classes.index(resolved_target.value)
                if resolved_target.value in model_classes
                else 0
            )

            if self._explainer == "catboost_native_shap":
                from catboost import Pool

                pool = Pool(df, cat_features=cat_cols)
                sv = np.asarray(
                    self._classifier.model.get_feature_importance(pool, type="ShapValues"),
                    dtype=np.float64,
                )
                if sv.ndim == 3:
                    row_shap = sv[0, class_idx, :-1]
                    base_val = float(sv[0, class_idx, -1])
                else:
                    row_shap = sv[0, :-1]
                    base_val = float(sv[0, -1])
            else:
                shap_values = self._explainer.shap_values(df)
                if isinstance(shap_values, list):
                    row_shap = np.asarray(shap_values[class_idx][0], dtype=np.float64)
                else:
                    arr = np.asarray(shap_values, dtype=np.float64)
                    if arr.ndim == 3:
                        row_shap = arr[0, :, class_idx]
                    else:
                        row_shap = arr[0]

                expected_val = self._explainer.expected_value
                if isinstance(expected_val, (list, np.ndarray)):
                    base_val = float(np.asarray(expected_val).ravel()[class_idx])
                else:
                    base_val = float(expected_val)

            contributions = self._build_ranked_contributions(
                feature_names=feature_names,
                feature_dict=features.feature_dict,
                shap_vector=row_shap,
                top_k=top_k,
            )
            return ShapExplanationsOutput(
                explanation_status=ExplanationStatus.SHAP_COMPUTED,
                is_mock=False,
                target_class=resolved_target,
                base_value=round(base_val, 6),
                top_features=contributions,
                summary=f"Computed exact TreeSHAP attributions for class '{resolved_target.value}'.",
            )

        # Case 2: Mock / development mode
        if self._settings.is_mock_mode:
            return self._mock_explain(features.feature_dict, resolved_target, top_k)

        # Case 3: Untrained model in non-mock mode -> explicit status, no fabricated SHAP values
        return ShapExplanationsOutput(
            explanation_status=ExplanationStatus.MODEL_NOT_TRAINED,
            is_mock=False,
            target_class=resolved_target,
            base_value=None,
            top_features=[],
            summary=(
                "Trained CatBoost model is not available; SHAP explanations cannot be computed."
            ),
        )

    @staticmethod
    def _build_ranked_contributions(
        feature_names: list[str],
        feature_dict: dict[str, Any],
        shap_vector: np.ndarray,
        top_k: int,
    ) -> list[ShapFeatureContribution]:
        ranked_indices = np.argsort(np.abs(shap_vector))[::-1][:top_k]
        items: list[ShapFeatureContribution] = []
        for idx in ranked_indices:
            name = feature_names[int(idx)]
            val = float(shap_vector[int(idx)])
            direction = (
                "increases_risk"
                if val > 1e-6
                else ("decreases_risk" if val < -1e-6 else "neutral")
            )
            items.append(
                ShapFeatureContribution(
                    feature=name,
                    value=to_python_scalar(feature_dict.get(name)),
                    shap_value=round(val, 6),
                    impact_direction=direction,
                )
            )
        return items

    @staticmethod
    def _mock_explain(
        feature_dict: dict[str, Any],
        target_class: ReturnClass,
        top_k: int,
    ) -> ShapExplanationsOutput:
        """Deterministic integration-testing feature attribution proxy for mock mode."""
        beh_risk = float(feature_dict.get("behavioural_risk_score", 0.0))
        photos = int(feature_dict.get("evidence_photos_count", 0))
        refund_ratio = float(feature_dict.get("refund_to_item_value_ratio", 1.0))
        return_rate = float(feature_dict.get("customer_return_rate", 0.0))
        prior_flags = int(feature_dict.get("prior_abusive_flags", 0))
        is_final_sale = int(feature_dict.get("is_final_sale", 0))
        nlp_risk = float(feature_dict.get("nlp_risk_score", 0.0))
        if nlp_risk < 0:
            nlp_risk = 0.0

        proxy_scores: dict[str, float] = {
            "behavioural_risk_score": round(beh_risk * 0.35, 6),
            "prior_abusive_flags": round(min(prior_flags * 0.12, 0.35), 6),
            "customer_return_rate": round((return_rate - 0.2) * 0.25, 6),
            "evidence_photos_count": round(-0.08 * min(photos, 3) if photos > 0 else 0.06, 6),
            "refund_to_item_value_ratio": round((refund_ratio - 1.0) * 0.20, 6),
            "is_final_sale": round(0.10 if is_final_sale else -0.02, 6),
            "nlp_risk_score": round((nlp_risk - 0.15) * 0.20, 6),
            "days_since_order": round(
                0.04 if float(feature_dict.get("days_since_order", 0.0)) > 30 else -0.03,
                6,
            ),
        }

        sorted_items = sorted(
            proxy_scores.items(), key=lambda kv: abs(kv[1]), reverse=True
        )[:top_k]

        contributions = [
            ShapFeatureContribution(
                feature=name,
                value=to_python_scalar(feature_dict.get(name)),
                shap_value=score,
                impact_direction=(
                    "increases_risk"
                    if score > 1e-6
                    else ("decreases_risk" if score < -1e-6 else "neutral")
                ),
                description="Mock development attribution proxy (not a trained TreeExplainer value).",
            )
            for name, score in sorted_items
        ]

        return ShapExplanationsOutput(
            explanation_status=ExplanationStatus.MOCK_DEVELOPMENT,
            is_mock=True,
            target_class=target_class,
            base_value=0.15,
            top_features=contributions,
            summary=(
                "MOCK DEVELOPMENT MODE: Placeholder feature contributions generated for API "
                "integration testing only."
            ),
        )
