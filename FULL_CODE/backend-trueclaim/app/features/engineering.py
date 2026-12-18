"""Module 2: Structured feature engineering for CatBoost and SHAP (aligned with R2 needed features)."""

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

import joblib
import numpy as np
import pandas as pd
from scipy.sparse import hstack

from app.core.config import Settings
from app.core.constants import RETURN_CLASSES
from app.core.logging import get_logger
from app.features.behavioural import BehaviouralAnalysisResult
from app.features.preprocessing import PreprocessedReturnRecord
from app.schemas.common import ClassProbabilities
from app.schemas.prediction import NLPFindings


logger = get_logger(__name__)

# Canonical ordered feature schema expected by the trained R2 CatBoost & SHAP pipeline
NUMERIC_FEATURES: tuple[str, ...] = (
    "days_since_delivery",
    "delivery_days",
    "item_price_inr",
    "order_value_inr",
    "item_to_order_ratio",
    "discount_pct",
    "items_in_order",
    "returned_items_same_order",
    "distinct_sizes_returned_order",
    "customer_tenure_days",
    "prior_orders_count",
    "prior_return_rate",
    "cust_prior_returns_in_log",
    "cust_returns_30d",
    "cust_returns_90d",
    "cust_days_since_prev_return",
    "cust_prior_late_returns",
    "cust_prior_avg_price",
    "price_diff_from_cust_avg",
    "cust_same_text_before",
    "cust_max_text_sim_before",
    "cust_same_prod_before",
    "product_mrp_inr",
    "prod_prior_returns_count",
    "prod_fit_rate_causal",
    "prod_qual_rate_causal",
    "prod_wrong_rate_causal",
    "size_chart_mean_dev_cm",
    "nlp_prob_abusive",
    "nlp_prob_genuine_quality",
    "nlp_prob_genuine_fit",
    "nlp_prob_genuine_wrong_item",
    "nlp_text_length",
    "nlp_has_empty_used_kw",
    "nlp_has_fit_kw",
    "nlp_has_quality_kw",
    "nlp_has_wrong_kw",
)

CATEGORICAL_FEATURES: tuple[str, ...] = (
    "category",
    "sub_category",
    "payment_method",
    "fulfilment_centre",
    "size_ordered",
    "fabric",
    "fit_type",
    "city_tier",
)

FEATURE_COLUMNS: tuple[str, ...] = NUMERIC_FEATURES + CATEGORICAL_FEATURES

_EMPTY_USED_RE = re.compile(
    r"empty|khali|khaali|nothing was there|kuch nahi tha|kuch bhi nahi|"
    r"used product|already worn|pehna hua|istemal|missing item|dabba khali|box was empty"
)
_FIT_RE = re.compile(
    r"size|fit|tight|loose|small|large|chhota|chota|bada|badi|dheela|tang|"
    r"naap|shoulder|waist|length|sleeve|measurement|chart"
)
_QUAL_RE = re.compile(
    r"defect|damag|torn|stitch|silai|phata|fata|stain|broken|mirror|"
    r"colour bleed|color bleed|fade|bad quality|ghatiya|bekar|kharab|zip|zipper"
)
_WRONG_RE = re.compile(
    r"wrong|alag|different|galat|nahin mangaya|nahi mangaya|not what i ordered|dusra|exchange"
)

_PAYMENT_MAP = {
    "cod": "COD",
    "upi": "UPI",
    "card": "Card",
    "wallet": "Wallet",
    "netbanking": "NetBanking",
    "bank_transfer": "NetBanking",
    "bnpl": "Card",
    "gift_card": "Wallet",
}


@dataclass(frozen=True)
class EngineeredFeatures:
    """Single-row DataFrame (exact model columns) plus raw dictionary for SHAP & mock compat."""

    dataframe: pd.DataFrame
    feature_dict: dict[str, Any]


class StructuredFeatureEngineer:
    """Builds model-ready R2 features from validated domain entities."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._artifacts: dict[str, Any] | None = None
        if settings is not None:
            self._load_artifacts(settings.r2_feature_artifacts_path)

    def _load_artifacts(self, path: Path) -> None:
        if not path.exists():
            self._artifacts = None
            return
        try:
            loaded = joblib.load(path)
            if isinstance(loaded, dict):
                self._artifacts = loaded
                logger.info("Loaded R2 feature artifacts from %s", path)
        except Exception as exc:
            logger.warning("Could not load R2 feature artifacts at %s: %s", path, exc)
            self._artifacts = None

    @property
    def has_nlp_artifacts(self) -> bool:
        return bool(
            self._artifacts
            and "word_vectorizer" in self._artifacts
            and "char_vectorizer" in self._artifacts
            and "text_logreg" in self._artifacts
        )

    def predict_text_probabilities(self, text: str) -> ClassProbabilities | None:
        """Predict 4-class text probabilities using the fitted multilingual TF-IDF + LogReg bundle."""
        if not self.has_nlp_artifacts or self._artifacts is None:
            return None
        vec_w = self._artifacts["word_vectorizer"]
        vec_c = self._artifacts["char_vectorizer"]
        clf = self._artifacts["text_logreg"]
        X_txt = hstack([vec_w.transform([text]), vec_c.transform([text])])
        probs = clf.predict_proba(X_txt)[0]
        cls_list = [str(c) for c in clf.classes_]
        prob_map = {
            cls: float(probs[cls_list.index(cls)]) if cls in cls_list else 0.25
            for cls in RETURN_CLASSES
        }
        total = sum(prob_map.values()) or 1.0
        norm = {k: round(v / total, 6) for k, v in prob_map.items()}
        residual = 1.0 - sum(norm.values())
        top_k = max(norm.items(), key=lambda item: item[1])[0]
        norm[top_k] = round(norm[top_k] + residual, 6)
        return ClassProbabilities(**norm)

    def build_features(
        self,
        record: PreprocessedReturnRecord,
        behavioural: BehaviouralAnalysisResult,
        nlp_findings: NLPFindings | None = None,
    ) -> EngineeredFeatures:
        artifacts = self._artifacts or {}
        prod_catalog = artifacts.get("product_catalog_attrs", {})
        prod_priors = artifacts.get("product_priors", {})
        global_priors = artifacts.get(
            "global_priors",
            {"fit_rate": 0.48, "quality_rate": 0.28, "wrong_item_rate": 0.16},
        )
        sc_devs = artifacts.get("size_chart_deviations", {})
        cust_tiers = artifacts.get("customer_tiers", {})

        cat_entry = prod_catalog.get(record.product_id, {})
        prior_entry = prod_priors.get(record.product_id, {})

        if record.days_since_delivery_override is not None:
            days_since_delivery = float(record.days_since_delivery_override)
        elif record.delivered_at is not None:
            days_since_delivery = max(
                (record.requested_at - record.delivered_at).total_seconds() / 86400.0,
                0.0,
            )
        else:
            days_since_delivery = max(
                (record.requested_at - record.order_placed_at).total_seconds() / 86400.0,
                0.0,
            )

        if record.delivery_days_override is not None:
            delivery_days = float(record.delivery_days_override)
        elif record.delivered_at is not None:
            delivery_days = max(
                (record.delivered_at - record.order_placed_at).total_seconds() / 86400.0,
                0.0,
            )
        else:
            delivery_days = 3.0

        item_price = float(record.unit_price)
        order_value = float(max(record.order_total_amount, 1.0))
        item_to_order_ratio = float(item_price / order_value)

        if record.discount_pct_override is not None:
            discount_pct = float(record.discount_pct_override)
        elif record.item_discount_applied > 0 and item_price > 0:
            discount_pct = float(
                min(100.0, 100.0 * record.item_discount_applied / (item_price + record.item_discount_applied))
            )
        elif record.order_discount_amount > 0 and order_value > 0:
            discount_pct = float(
                min(100.0, 100.0 * record.order_discount_amount / (order_value + record.order_discount_amount))
            )
        else:
            discount_pct = 0.0

        items_in_order = int(record.items_in_order or max(record.quantity_ordered, 1))
        returned_items_same_order = int(record.returned_items_same_order or max(record.quantity_returned, 1))
        distinct_sizes_returned_order = int(record.distinct_sizes_returned_order or 1)

        prior_orders_count = int(record.total_orders_count)
        prior_return_rate = (
            float(record.prior_return_rate_override)
            if record.prior_return_rate_override is not None
            else float(behavioural.customer_return_rate)
        )

        cust_prior_avg_price = (
            float(record.cust_prior_avg_price)
            if record.cust_prior_avg_price is not None
            else (
                float(record.lifetime_refund_amount / max(record.total_returns_count, 1))
                if record.total_returns_count > 0 and record.lifetime_refund_amount > 0
                else -1.0
            )
        )
        price_diff_from_cust_avg = (
            float(item_price - cust_prior_avg_price) if cust_prior_avg_price > 0 else 0.0
        )

        size_ordered = str(record.size_ordered or "M")
        sc_dev = (
            float(record.size_chart_mean_dev_cm)
            if record.size_chart_mean_dev_cm is not None
            else float(sc_devs.get((record.product_id, size_ordered), 0.0))
        )

        product_mrp = float(cat_entry.get("price_inr") or item_price)
        prod_prior_returns_count = int(
            record.historical_returns_count
            if record.historical_returns_count is not None
            else prior_entry.get("count", 0)
        )
        prod_fit_rate = float(
            record.historical_fit_issue_rate
            if record.historical_fit_issue_rate is not None
            else prior_entry.get("fit_rate", global_priors["fit_rate"])
        )
        prod_qual_rate = float(
            record.historical_defect_rate
            if record.historical_defect_rate is not None
            else prior_entry.get("quality_rate", global_priors["quality_rate"])
        )
        prod_wrong_rate = float(
            record.historical_wrong_item_rate
            if record.historical_wrong_item_rate is not None
            else prior_entry.get("wrong_item_rate", global_priors["wrong_item_rate"])
        )

        text_clean = record.reason_text_clean or ""
        text_lower = text_clean.lower()

        text_probs = self.predict_text_probabilities(text_clean)
        if text_probs is not None:
            nlp_p_ab = text_probs.abusive
            nlp_p_qual = text_probs.genuine_quality
            nlp_p_fit = text_probs.genuine_fit
            nlp_p_wrong = text_probs.genuine_wrong_item
        elif nlp_findings is not None and nlp_findings.class_signal_scores is not None:
            nlp_p_ab = nlp_findings.class_signal_scores.abusive
            nlp_p_qual = nlp_findings.class_signal_scores.genuine_quality
            nlp_p_fit = nlp_findings.class_signal_scores.genuine_fit
            nlp_p_wrong = nlp_findings.class_signal_scores.genuine_wrong_item
        else:
            nlp_p_ab = 0.08
            nlp_p_qual = 0.28
            nlp_p_fit = 0.48
            nlp_p_wrong = 0.16

        city_tier = record.city_tier or (
            str(cust_tiers[record.customer_id])
            if record.customer_id in cust_tiers
            else "unknown"
        )
        category = str(cat_entry.get("category") or record.product_category or "unknown")
        sub_category = str(cat_entry.get("sub_category") or record.product_subcategory or "unknown")
        fabric = str(record.fabric or cat_entry.get("fabric") or "unknown")
        fit_type = str(record.fit_type or cat_entry.get("fit_type") or "unknown")
        fulfilment_centre = str(record.fulfilment_centre or "FC-DEL-1")
        payment_method = _PAYMENT_MAP.get(record.payment_method.lower(), record.payment_method)

        model_features: dict[str, Any] = {
            "days_since_delivery": round(days_since_delivery, 2),
            "delivery_days": round(delivery_days, 2),
            "item_price_inr": round(item_price, 2),
            "order_value_inr": round(order_value, 2),
            "item_to_order_ratio": round(item_to_order_ratio, 6),
            "discount_pct": round(discount_pct, 2),
            "items_in_order": items_in_order,
            "returned_items_same_order": returned_items_same_order,
            "distinct_sizes_returned_order": distinct_sizes_returned_order,
            "customer_tenure_days": round(float(behavioural.account_age_days), 2),
            "prior_orders_count": prior_orders_count,
            "prior_return_rate": round(prior_return_rate, 4),
            "cust_prior_returns_in_log": int(record.total_returns_count),
            "cust_returns_30d": int(record.returns_last_30d),
            "cust_returns_90d": int(record.returns_last_90d),
            "cust_days_since_prev_return": 999.0 if record.total_returns_count == 0 else 30.0,
            "cust_prior_late_returns": int(record.cust_prior_late_returns),
            "cust_prior_avg_price": round(cust_prior_avg_price, 2),
            "price_diff_from_cust_avg": round(price_diff_from_cust_avg, 2),
            "cust_same_text_before": int(record.cust_same_text_before),
            "cust_max_text_sim_before": float(record.cust_max_text_sim_before),
            "cust_same_prod_before": 0,
            "product_mrp_inr": round(product_mrp, 2),
            "prod_prior_returns_count": prod_prior_returns_count,
            "prod_fit_rate_causal": round(prod_fit_rate, 6),
            "prod_qual_rate_causal": round(prod_qual_rate, 6),
            "prod_wrong_rate_causal": round(prod_wrong_rate, 6),
            "size_chart_mean_dev_cm": round(sc_dev, 4),
            "nlp_prob_abusive": float(nlp_p_ab),
            "nlp_prob_genuine_quality": float(nlp_p_qual),
            "nlp_prob_genuine_fit": float(nlp_p_fit),
            "nlp_prob_genuine_wrong_item": float(nlp_p_wrong),
            "nlp_text_length": len(text_clean),
            "nlp_has_empty_used_kw": int(bool(_EMPTY_USED_RE.search(text_lower))),
            "nlp_has_fit_kw": int(bool(_FIT_RE.search(text_lower))),
            "nlp_has_quality_kw": int(bool(_QUAL_RE.search(text_lower))),
            "nlp_has_wrong_kw": int(bool(_WRONG_RE.search(text_lower))),
            # Categorical features
            "category": category,
            "sub_category": sub_category,
            "payment_method": payment_method,
            "fulfilment_centre": fulfilment_centre,
            "size_ordered": size_ordered,
            "fabric": fabric,
            "fit_type": fit_type,
            "city_tier": str(city_tier),
        }

        df = pd.DataFrame([model_features], columns=list(FEATURE_COLUMNS))

        # Auxiliary mock-development compatibility metadata (excluded from model dataframe)
        item_gross_returned = max(record.unit_price * record.quantity_returned, 1e-6)
        full_dict = {
            **model_features,
            "behavioural_risk_score": float(behavioural.behavioural_risk_score),
            "evidence_photos_count": int(record.evidence_photos_count),
            "prior_abusive_flags": int(record.prior_abusive_flags),
            "is_final_sale": int(record.is_final_sale),
            "refund_to_item_value_ratio": float(record.requested_refund_amount / item_gross_returned),
            "reason_code": record.reason_code,
            "claimed_condition": record.claimed_condition,
            "customer_return_rate": float(behavioural.customer_return_rate),
            "nlp_risk_score": float(nlp_findings.nlp_risk_score) if nlp_findings and nlp_findings.nlp_risk_score is not None else float(nlp_p_ab),
            "days_since_order": float(max((record.requested_at - record.order_placed_at).total_seconds() / 86400.0, 0.0)),
        }
        return EngineeredFeatures(dataframe=df, feature_dict=full_dict)
