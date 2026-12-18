"""R2 dataset & model intelligence service backing ReturnIQ frontend workspaces."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from threading import RLock
from typing import Any

import numpy as np
import pandas as pd

from app.agents.investigation_agent import ReturnInvestigationAgent
from app.core.config import Settings
from app.core.constants import ReturnClass
from app.core.exceptions import ResourceNotFoundError
from app.core.logging import get_logger
from app.decision_engine.engine import CostSensitiveDecisionEngine
from app.explainability.shap_explainer import ReturnShapExplainer
from app.features.behavioural import CustomerBehaviouralAnalyzer
from app.features.engineering import StructuredFeatureEngineer
from app.features.preprocessing import ReturnPreprocessor
from app.ml.calibration import ProbabilityCalibratorAndRiskFuser
from app.ml.classifier import CatBoostReturnClassifier
from app.nlp.analyzer import MultilingualReturnNLPAnalyzer
from app.schemas.return_data import (
    CustomerInput,
    OrderInput,
    OrderItemInput,
    ProductInput,
    ReturnAnalysisPayload,
    ReturnRequestInput,
)
from app.services.persistence import PredictionAndIntegrationRepository


logger = get_logger(__name__)

_FC_META: dict[str, dict[str, Any]] = {
    "FC-DEL-1": {"city": "Delhi NCR", "region": "North India", "lat": 28.61, "lng": 77.21},
    "FC-MUM-1": {"city": "Mumbai", "region": "West India", "lat": 19.08, "lng": 72.88},
    "FC-BLR-1": {"city": "Bengaluru", "region": "South India", "lat": 12.97, "lng": 77.59},
    "FC-HYD-1": {"city": "Hyderabad", "region": "South Central", "lat": 17.39, "lng": 78.49},
    "FC-KOL-1": {"city": "Kolkata", "region": "East India", "lat": 22.57, "lng": 88.36},
}

_PAYMENT_REVERSE = {
    "COD": "cod",
    "UPI": "upi",
    "Card": "card",
    "Wallet": "wallet",
    "NetBanking": "netbanking",
}


class R2WorkspaceService:
    """Provides real R2 model metrics, scored cases, product/size-chart insights,
    customer timelines, and copilot Q&A."""

    def __init__(
        self,
        settings: Settings,
        classifier: CatBoostReturnClassifier,
        preprocessor: ReturnPreprocessor,
        behavioural_analyzer: CustomerBehaviouralAnalyzer,
        nlp_analyzer: MultilingualReturnNLPAnalyzer,
        feature_engineer: StructuredFeatureEngineer,
        calibrator: ProbabilityCalibratorAndRiskFuser,
        shap_explainer: ReturnShapExplainer,
        decision_engine: CostSensitiveDecisionEngine,
        repository: PredictionAndIntegrationRepository,
        investigation_agent: ReturnInvestigationAgent,
    ) -> None:
        self._settings = settings
        self._classifier = classifier
        self._preprocessor = preprocessor
        self._behavioural = behavioural_analyzer
        self._nlp = nlp_analyzer
        self._feature_engineer = feature_engineer
        self._calibrator = calibrator
        self._shap = shap_explainer
        self._decision_engine = decision_engine
        self._repository = repository
        self._agent = investigation_agent

        self._lock = RLock()
        self._loaded = False
        self._scored_test: pd.DataFrame | None = None
        self._train_df: pd.DataFrame | None = None
        self._test_df: pd.DataFrame | None = None
        self._products_df: pd.DataFrame | None = None
        self._customers_df: pd.DataFrame | None = None
        self._size_charts_df: pd.DataFrame | None = None
        self._metadata: dict[str, Any] = {}
        self._r2_cost_matrix: dict[str, Any] = {}

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            meta_path = self._settings.model_metadata_path
            if meta_path.exists():
                try:
                    self._metadata = json.loads(meta_path.read_text(encoding="utf-8"))
                except Exception as exc:
                    logger.warning("Failed reading model metadata: %s", exc)

            r2_cm_path = Path(self._settings.cost_matrix_path).parent / "r2_cost_matrix.json"
            if r2_cm_path.exists():
                try:
                    self._r2_cost_matrix = json.loads(r2_cm_path.read_text(encoding="utf-8"))
                except Exception as exc:
                    logger.warning("Failed reading R2 cost matrix: %s", exc)

            scored_path = self._settings.r2_test_scored_path
            if scored_path.exists():
                try:
                    self._scored_test = pd.read_csv(scored_path)
                except Exception as exc:
                    logger.warning("Failed reading r2_test_scored.csv: %s", exc)

            data_dir = Path(self._settings.r2_data_dir)
            if data_dir.exists():
                for attr, fname in (
                    ("_train_df", "return_requests_train.csv"),
                    ("_test_df", "return_requests_test.csv"),
                    ("_products_df", "products.csv"),
                    ("_customers_df", "customers.csv"),
                    ("_size_charts_df", "size_charts.csv"),
                ):
                    fpath = data_dir / fname
                    if fpath.exists():
                        try:
                            setattr(self, attr, pd.read_csv(fpath))
                        except Exception as exc:
                            logger.warning("Failed reading %s: %s", fpath, exc)

            self._loaded = True

    def _case_row_to_payload(self, row: dict[str, Any]) -> ReturnAnalysisPayload:
        req_date = pd.Timestamp(str(row.get("return_request_date", "2026-08-01")))
        ord_date = pd.Timestamp(str(row.get("order_date", "2026-07-24")))
        del_date = pd.Timestamp(str(row.get("delivery_date", "2026-07-28")))
        tenure = max(int(float(row.get("customer_tenure_days") or 90)), 1)
        signup_dt = min(req_date - pd.Timedelta(days=tenure), ord_date - pd.Timedelta(days=1))

        prior_orders = max(int(float(row.get("prior_orders_count") or 0)), 0)
        raw_prr = row.get("prior_return_rate")
        prr = float(raw_prr) if raw_prr is not None and not pd.isna(raw_prr) else 0.0
        prior_returns = int(row.get("cust_prior_returns_in_log") or round(prior_orders * prr))
        r30 = min(int(row.get("cust_returns_30d") or 0), prior_returns)
        r90 = min(max(int(row.get("cust_returns_90d") or r30), r30), prior_returns)

        item_price = max(float(row.get("item_price_inr") or 999.0), 1.0)
        order_val = max(float(row.get("order_value_inr") or item_price), 1.0)
        items_in_ord = max(int(float(row.get("items_in_order") or 1)), 1)
        pay_raw = str(row.get("payment_method") or "Card")
        pay_method = _PAYMENT_REVERSE.get(pay_raw, pay_raw.lower())

        return ReturnAnalysisPayload(
            return_request=ReturnRequestInput(
                return_id=str(row["return_id"]),
                reason_code="general_return",
                reason_text=str(row.get("customer_reason") or ""),
                requested_at=req_date.to_pydatetime().replace(tzinfo=timezone.utc),
                return_channel="portal",
                evidence_photos_count=0,
                claimed_condition="unknown",
                refund_method="original_payment",
                requested_refund_amount=item_price,
                fulfilment_centre=str(row.get("fulfilment_centre") or "FC-DEL-1"),
                days_since_delivery=max(int(float(row.get("days_since_delivery") or 0)), 0),
                cust_same_text_before=max(int(float(row.get("cust_same_text_before") or 0)), 0),
                cust_max_text_sim_before=float(row.get("cust_max_text_sim_before") or 0.0),
                cust_prior_late_returns=max(int(float(row.get("cust_prior_late_returns") or 0)), 0),
            ),
            customer=CustomerInput(
                customer_id=str(row.get("customer_id") or "CUS-UNKNOWN"),
                account_created_at=signup_dt.to_pydatetime().replace(tzinfo=timezone.utc),
                total_orders_count=prior_orders,
                total_returns_count=prior_returns,
                returns_last_30d=r30,
                returns_last_90d=r90,
                lifetime_spend=max(order_val * max(prior_orders, 1), item_price),
                lifetime_refund_amount=item_price * prior_returns,
                verified_email=True,
                prior_abusive_flags=0,
                chargeback_count=0,
                country_code="IN",
                city_tier=str(row.get("city_tier")) if row.get("city_tier") is not None else None,
                prior_return_rate=prr if raw_prr is not None and not pd.isna(raw_prr) else None,
            ),
            order=OrderInput(
                order_id=str(row.get("order_id") or "ORD-UNKNOWN"),
                order_placed_at=ord_date.to_pydatetime().replace(tzinfo=timezone.utc),
                delivered_at=del_date.to_pydatetime().replace(tzinfo=timezone.utc),
                total_amount=order_val,
                currency="INR",
                payment_method=pay_method,
                discount_amount=0.0,
                is_first_order=(prior_orders == 0),
                shipping_country="IN",
                express_shipping=False,
                items_in_order=items_in_ord,
                delivery_days=max(int(float(row.get("delivery_days") or 3)), 0),
                discount_pct=float(row.get("discount_pct") or 0.0),
            ),
            order_item=OrderItemInput(
                order_item_id=f"item_{row['return_id']}",
                quantity_ordered=items_in_ord,
                quantity_returned=1,
                unit_price=item_price,
                discount_applied=0.0,
                size_ordered=str(row.get("size_ordered") or "M"),
                is_final_sale=False,
                was_gift=False,
            ),
            product=ProductInput(
                product_id=str(row.get("product_id") or "PRD-UNKNOWN"),
                sku=str(row.get("product_id") or "PRD-UNKNOWN"),
                category=str(row.get("category") or "Women Ethnic"),
                subcategory=str(row.get("sub_category") or "kurta"),
                brand=str(row.get("brand")) if row.get("brand") is not None and not pd.isna(row.get("brand")) else None,
                fabric=str(row.get("fabric")) if row.get("fabric") is not None and not pd.isna(row.get("fabric")) else None,
                fit_type=str(row.get("fit_type")) if row.get("fit_type") is not None and not pd.isna(row.get("fit_type")) else None,
                size_chart_mean_dev_cm=(
                    float(row["size_chart_mean_dev_cm"])
                    if row.get("size_chart_mean_dev_cm") is not None and not pd.isna(row.get("size_chart_mean_dev_cm"))
                    else None
                ),
            ),
        )

    @staticmethod
    def _clean_row(d: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in d.items():
            if isinstance(v, (np.integer,)):
                out[k] = int(v)
            elif isinstance(v, (np.floating, float)):
                out[k] = None if pd.isna(v) else float(v)
            elif pd.isna(v):
                out[k] = None
            else:
                out[k] = v
        return out

    def get_product_records(self, product_id: str) -> list[dict[str, Any]]:
        self._ensure_loaded()
        if self._scored_test is None:
            return []
        matches = self._scored_test[self._scored_test["product_id"] == product_id]
        if len(matches) == 0:
            return []
        records: list[dict[str, Any]] = []
        for row in matches.to_dict(orient="records"):
            records.append(
                {
                    "predicted_class": row.get("predicted_class"),
                    "class_probabilities": {
                        "abusive": row.get("prob_abusive"),
                        "genuine_quality": row.get("prob_genuine_quality"),
                        "genuine_fit": row.get("prob_genuine_fit"),
                        "genuine_wrong_item": row.get("prob_genuine_wrong_item"),
                    },
                    "nlp_findings": {"inferred_reason_theme": row.get("predicted_class")},
                }
            )
        return records

    def get_overview(self, organization_id: str | None = None) -> dict[str, Any]:
        self._ensure_loaded()
        eval_metrics = self._metadata.get("evaluation_metrics") or {}
        scored = self._scored_test
        train_df = self._train_df
        test_df = self._test_df

        total_train = int(len(train_df)) if train_df is not None else int(self._metadata.get("training_rows", 0))
        total_test = int(len(scored)) if scored is not None else int(self._metadata.get("test_rows_scored", 0))
        live_preds = list(self._repository._predictions.values())

        decision_counts = {"auto_approve": 0, "inspect": 0, "escalate": 0}
        complaint_counts = {"Fit": 0, "Quality": 0, "Wrong item": 0, "Abusive": 0}
        conf_bands = {"0–20%": 0, "21–40%": 0, "41–60%": 0, "61–80%": 0, "81–100%": 0}
        recent_cases: list[dict[str, Any]] = []
        fc_stats: list[dict[str, Any]] = []

        if scored is not None and len(scored) > 0:
            vc = scored["decision"].value_counts().to_dict()
            for k in decision_counts:
                decision_counts[k] = int(vc.get(k, 0))

            cls_vc = scored["predicted_class"].value_counts().to_dict()
            complaint_counts = {
                "Fit": int(cls_vc.get("genuine_fit", 0)),
                "Quality": int(cls_vc.get("genuine_quality", 0)),
                "Wrong item": int(cls_vc.get("genuine_wrong_item", 0)),
                "Abusive": int(cls_vc.get("abusive", 0)),
            }

            cvals = scored["confidence"].to_numpy(dtype=float)
            conf_bands = {
                "0–20%": int((cvals < 0.2).sum()),
                "21–40%": int(((cvals >= 0.2) & (cvals < 0.4)).sum()),
                "41–60%": int(((cvals >= 0.4) & (cvals < 0.6)).sum()),
                "61–80%": int(((cvals >= 0.6) & (cvals < 0.8)).sum()),
                "81–100%": int((cvals >= 0.8).sum()),
            }

            # Top flagged cases + recent cases for Overview table
            flagged_sample = scored.sort_values(
                ["confidence", "return_request_date"], ascending=[False, False]
            ).head(6)
            recent_cases = [
                self._clean_row(r) for r in flagged_sample.to_dict(orient="records")
            ]

            for fc_code, grp in scored.groupby("fulfilment_centre"):
                meta = _FC_META.get(str(fc_code), {"city": str(fc_code), "region": "India", "lat": 21.0, "lng": 78.0})
                n_fc = int(len(grp))
                flagged_fc = int((grp["decision"] != "auto_approve").sum())
                wrong_fc = int((grp["predicted_class"] == "genuine_wrong_item").sum())
                fit_fc = int((grp["predicted_class"] == "genuine_fit").sum())
                qual_fc = int((grp["predicted_class"] == "genuine_quality").sum())
                ab_fc = int((grp["predicted_class"] == "abusive").sum())
                fc_stats.append(
                    {
                        "fulfilment_centre": str(fc_code),
                        "city": meta["city"],
                        "region": meta["region"],
                        "lat": meta["lat"],
                        "lng": meta["lng"],
                        "total_returns": n_fc,
                        "flagged_returns": flagged_fc,
                        "flag_rate": round(flagged_fc / max(n_fc, 1), 4),
                        "avg_abuse_confidence": round(float(grp["confidence"].mean()), 4),
                        "class_counts": {
                            "genuine_fit": fit_fc,
                            "genuine_quality": qual_fc,
                            "genuine_wrong_item": wrong_fc,
                            "abusive": ab_fc,
                        },
                    }
                )
            fc_stats.sort(key=lambda x: x["total_returns"], reverse=True)

        # Monthly returns across train + test
        monthly_returns: list[dict[str, Any]] = []
        if train_df is not None and test_df is not None:
            all_dates = pd.concat(
                [train_df["return_request_date"], test_df["return_request_date"]],
                ignore_index=True,
            ).astype(str).str[:7]
            m_counts = all_dates.value_counts().sort_index()
            monthly_returns = [
                {"label": str(ym), "value": int(cnt)} for ym, cnt in m_counts.items()
            ]
        elif scored is not None:
            m_counts = scored["return_request_date"].astype(str).str[:7].value_counts().sort_index()
            monthly_returns = [
                {"label": str(ym), "value": int(cnt)} for ym, cnt in m_counts.items()
            ]

        total_flagged = decision_counts["inspect"] + decision_counts["escalate"]
        invs = (
            self._repository.list_investigations(organization_id)
            if organization_id
            else []
        )

        return {
            "connected": True,
            "model_status": self._classifier.status.value,
            "model_version": self._classifier.model_version,
            "is_trained": self._classifier.is_trained,
            "runtime_mode": self._settings.runtime_mode.value,
            "total_dataset_returns": total_train + total_test,
            "total_train_returns": total_train,
            "total_test_scored": total_test,
            "live_predictions_count": len(live_preds),
            "pending_review_count": total_flagged,
            "escalated_count": decision_counts["escalate"],
            "inspect_count": decision_counts["inspect"],
            "auto_approve_count": decision_counts["auto_approve"],
            "active_investigations_count": len(invs),
            "validation_metrics": {
                "primary_score_without_size_chart": eval_metrics.get("primary_score_without_size_chart"),
                "estimated_primary_score_with_size_chart": eval_metrics.get("estimated_primary_score_with_size_chart"),
                "savings": eval_metrics.get("savings"),
                "fairness_score": eval_metrics.get("fairness_score"),
                "average_precision": eval_metrics.get("average_precision"),
                "brier": eval_metrics.get("brier"),
                "ece_10_bins": eval_metrics.get("ece_10_bins"),
                "multiclass_accuracy": eval_metrics.get("multiclass_accuracy"),
                "flag_precision": eval_metrics.get("flag_precision"),
                "flag_recall": eval_metrics.get("flag_recall"),
            },
            "monthly_returns": monthly_returns,
            "decision_distribution": [
                {"label": "Auto-approve", "value": decision_counts["auto_approve"]},
                {"label": "Inspect", "value": decision_counts["inspect"]},
                {"label": "Escalate", "value": decision_counts["escalate"]},
            ],
            "confidence_distribution": [
                {"label": k, "value": v} for k, v in conf_bands.items()
            ],
            "complaint_distribution": [
                {"label": k, "value": v} for k, v in complaint_counts.items()
            ],
            "fulfilment_centres": fc_stats,
            "recent_cases": recent_cases,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def list_cases(
        self,
        search: str = "",
        decision: str = "all",
        category: str = "all",
        predicted_class: str = "all",
        limit: int = 40,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._ensure_loaded()
        if self._scored_test is None:
            return {"cases": [], "total": 0, "categories": []}

        df = self._scored_test
        all_categories = sorted(df["category"].dropna().unique().tolist())

        mask = pd.Series(True, index=df.index)
        if decision and decision.lower() != "all":
            mask &= df["decision"].str.lower() == decision.lower()
        if category and category.lower() != "all":
            mask &= df["category"].str.lower() == category.lower()
        if predicted_class and predicted_class.lower() != "all":
            mask &= df["predicted_class"].str.lower() == predicted_class.lower()

        q = search.strip().lower()
        if q:
            haystack = (
                df["return_id"].astype(str)
                + " "
                + df["customer_id"].astype(str)
                + " "
                + df["product_id"].astype(str)
                + " "
                + df["category"].astype(str)
                + " "
                + df["sub_category"].astype(str)
                + " "
                + df["fulfilment_centre"].astype(str)
                + " "
                + df["customer_reason"].fillna("").astype(str)
            ).str.lower()
            mask &= haystack.str.contains(q, regex=False)

        filtered = df.loc[mask].sort_values(
            ["confidence", "return_request_date"], ascending=[False, False]
        )
        total = int(len(filtered))
        page_df = filtered.iloc[offset : offset + limit]
        cases = [self._clean_row(r) for r in page_df.to_dict(orient="records")]
        return {"cases": cases, "total": total, "categories": all_categories}

    def get_case_detail(self, return_id: str, organization_id: str) -> dict[str, Any]:
        self._ensure_loaded()
        row_dict: dict[str, Any] | None = None

        if self._scored_test is not None:
            matches = self._scored_test[self._scored_test["return_id"] == return_id]
            if len(matches) > 0:
                row_dict = self._clean_row(matches.iloc[0].to_dict())

        if row_dict is None and self._train_df is not None:
            matches = self._train_df[self._train_df["return_id"] == return_id]
            if len(matches) > 0:
                row_dict = self._clean_row(matches.iloc[0].to_dict())

        if row_dict is None:
            # Check live repository predictions
            stored = self._repository.find_latest_prediction_by_return(return_id, organization_id)
            if stored is None:
                raise ResourceNotFoundError(f"Return case '{return_id}' was not found.")
            return {
                "case": stored,
                "live_prediction": stored.get("response_payload"),
                "payload": stored.get("request_payload"),
                "evidence_records": [
                    e.model_dump(mode="json")
                    for e in self._repository.list_evidence_for_return(return_id, organization_id)
                ],
                "investigations": [
                    i.model_dump(mode="json")
                    for i in self._repository.list_investigations(organization_id, return_id=return_id)
                ],
            }

        payload = self._case_row_to_payload(row_dict)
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
        target_cls = ReturnClass.ABUSIVE
        if cal_res is not None:
            top_c, _ = cal_res.class_probabilities.top_class()
            target_cls = ReturnClass(top_c)
        shap_abusive = self._shap.explain(
            features=engineered, target_class=ReturnClass.ABUSIVE, top_k=8
        )
        shap_predicted = self._shap.explain(
            features=engineered, target_class=target_cls, top_k=8
        )

        evidence_records = [
            e.model_dump(mode="json")
            for e in self._repository.list_evidence_for_return(return_id, organization_id)
        ]
        investigations = [
            i.model_dump(mode="json")
            for i in self._repository.list_investigations(organization_id, return_id=return_id)
        ]
        audit_history = [
            h.model_dump(mode="json")
            for h in self._repository.list_decision_history_for_return(return_id, organization_id)
        ]

        return {
            "case": row_dict,
            "payload": payload.model_dump(mode="json"),
            "live_probabilities": (
                cal_res.class_probabilities.as_dict() if cal_res else None
            ),
            "shap_abusive": shap_abusive.model_dump(mode="json"),
            "shap_predicted": shap_predicted.model_dump(mode="json"),
            "behavioural_indicators": [ind.model_dump(mode="json") for ind in behavioural.indicators],
            "evidence_records": evidence_records,
            "investigations": investigations,
            "audit_history": audit_history,
        }

    def get_analytics(self, date_range: str = "all", interval: str = "monthly") -> dict[str, Any]:
        self._ensure_loaded()
        scored = self._scored_test
        train_df = self._train_df
        test_df = self._test_df
        eval_metrics = self._metadata.get("evaluation_metrics") or {}

        frames: list[pd.DataFrame] = []
        if train_df is not None:
            frames.append(train_df[["return_request_date", "category", "sub_category", "label"]])
        if scored is not None:
            frames.append(
                scored[["return_request_date", "category", "sub_category", "predicted_class"]].rename(
                    columns={"predicted_class": "label"}
                )
            )
        elif test_df is not None:
            frames.append(test_df[["return_request_date", "category", "sub_category"]].assign(label="unlabeled"))

        if not frames:
            return {"trend": [], "categories": [], "performance": eval_metrics}

        combined = pd.concat(frames, ignore_index=True)
        combined["dt"] = pd.to_datetime(combined["return_request_date"])
        max_dt = combined["dt"].max()
        if date_range == "30d":
            combined = combined[combined["dt"] >= max_dt - pd.Timedelta(days=30)]
        elif date_range == "90d":
            combined = combined[combined["dt"] >= max_dt - pd.Timedelta(days=90)]
        elif date_range == "180d":
            combined = combined[combined["dt"] >= max_dt - pd.Timedelta(days=180)]

        if interval == "daily":
            recent = combined[combined["dt"] >= max_dt - pd.Timedelta(days=30)]
            grp = recent.groupby(recent["dt"].dt.strftime("%m-%d")).size().sort_index()
            trend = [{"label": str(k), "value": int(v)} for k, v in grp.items()]
        else:
            grp = combined.groupby(combined["dt"].dt.strftime("%Y-%m")).size().sort_index()
            trend = [{"label": str(k), "value": int(v)} for k, v in grp.items()]

        cat_vc = combined["category"].value_counts()
        categories = [{"label": str(k), "value": int(v)} for k, v in cat_vc.items()]

        return {
            "total_filtered_returns": int(len(combined)),
            "date_range": date_range,
            "interval": interval,
            "trend": trend,
            "categories": categories,
            "performance": eval_metrics,
        }

    def get_products_overview(self) -> dict[str, Any]:
        self._ensure_loaded()
        top5 = self._metadata.get("size_chart_top5") or []
        products_df = self._products_df
        scored = self._scored_test
        train_df = self._train_df

        category_breakdown: list[dict[str, Any]] = []
        fit_signals: list[dict[str, Any]] = []
        subcat_fit: list[dict[str, Any]] = []

        if train_df is not None:
            cat_vc = train_df["category"].value_counts()
            category_breakdown = [{"label": str(k), "value": int(v)} for k, v in cat_vc.items()]
            fit_rows = train_df[train_df["label"] == "genuine_fit_issue"]
            sub_vc = fit_rows["sub_category"].value_counts().head(6)
            subcat_fit = [{"label": str(k), "value": int(v)} for k, v in sub_vc.items()]

            # Parse fit keyword signals from genuine_fit_issue reasons
            reasons = fit_rows["customer_reason"].fillna("").str.lower()
            fit_signals = [
                {"label": "Too small / tight", "value": int(reasons.str.contains(r"small|tight|chhot|tang", regex=True).sum())},
                {"label": "Too large / loose", "value": int(reasons.str.contains(r"large|loose|bad[ai]|dheel", regex=True).sum())},
                {"label": "Length / sleeve", "value": int(reasons.str.contains(r"length|long|short|sleeve|lambai", regex=True).sum())},
                {"label": "Size chart mismatch", "value": int(reasons.str.contains(r"chart|measurement|naap|shoulder|waist", regex=True).sum())},
            ]
        elif scored is not None:
            cat_vc = scored["category"].value_counts()
            category_breakdown = [{"label": str(k), "value": int(v)} for k, v in cat_vc.items()]

        catalog_sample: list[dict[str, Any]] = []
        if products_df is not None:
            # Return top 15 products by total returns
            if train_df is not None:
                counts = train_df.groupby("product_id").size().rename("train_returns")
                fit_counts = (
                    train_df[train_df["label"] == "genuine_fit_issue"]
                    .groupby("product_id")
                    .size()
                    .rename("train_fit_returns")
                )
                merged = products_df.merge(counts, on="product_id", how="left").merge(
                    fit_counts, on="product_id", how="left"
                )
                merged["train_returns"] = merged["train_returns"].fillna(0).astype(int)
                merged["train_fit_returns"] = merged["train_fit_returns"].fillna(0).astype(int)
                top_prods = merged.sort_values("train_fit_returns", ascending=False).head(15)
                catalog_sample = [self._clean_row(r) for r in top_prods.to_dict(orient="records")]

        return {
            "size_chart_top5": top5,
            "category_breakdown": category_breakdown,
            "fit_signals": fit_signals,
            "top_fit_subcategories": subcat_fit,
            "catalog_products": catalog_sample,
            "total_catalog_products": int(len(products_df)) if products_df is not None else 0,
        }

    def list_sample_customers(self, limit: int = 12) -> list[dict[str, Any]]:
        self._ensure_loaded()
        if self._scored_test is None:
            return []
        top_custs = (
            self._scored_test.groupby("customer_id")
            .agg(
                test_returns=("return_id", "count"),
                prior_orders=("prior_orders_count", "max"),
                prior_return_rate=("prior_return_rate", "max"),
                city_tier=("city_tier", "first"),
                max_confidence=("confidence", "max"),
            )
            .sort_values(["test_returns", "max_confidence"], ascending=[False, False])
            .head(limit)
            .reset_index()
        )
        return [self._clean_row(r) for r in top_custs.to_dict(orient="records")]

    def get_customer_profile(self, customer_id: str) -> dict[str, Any]:
        self._ensure_loaded()
        cid = customer_id.strip().upper()
        cust_row: dict[str, Any] = {}
        if self._customers_df is not None:
            m = self._customers_df[self._customers_df["customer_id"] == cid]
            if len(m) > 0:
                cust_row = self._clean_row(m.iloc[0].to_dict())

        history_rows: list[dict[str, Any]] = []
        if self._scored_test is not None:
            m_te = self._scored_test[self._scored_test["customer_id"] == cid]
            for r in m_te.to_dict(orient="records"):
                clean = self._clean_row(r)
                clean["split"] = "test_scored"
                history_rows.append(clean)
        if self._train_df is not None:
            m_tr = self._train_df[self._train_df["customer_id"] == cid]
            for r in m_tr.to_dict(orient="records"):
                clean = self._clean_row(r)
                clean["split"] = "train_historical"
                history_rows.append(clean)

        if not cust_row and not history_rows:
            raise ResourceNotFoundError(f"Customer '{cid}' was not found in the R2 dataset.")

        history_rows.sort(key=lambda x: str(x.get("return_request_date", "")), reverse=True)
        latest = history_rows[0] if history_rows else {}

        return {
            "customer_id": cid,
            "signup_date": cust_row.get("signup_date"),
            "city_tier": cust_row.get("city_tier") or latest.get("city_tier"),
            "tenure_days": latest.get("customer_tenure_days"),
            "prior_orders_count": latest.get("prior_orders_count"),
            "prior_return_rate": latest.get("prior_return_rate"),
            "total_logged_returns": len(history_rows),
            "privacy_note": "Return frequency is operational context, not proof of abuse.",
            "returns": history_rows[:25],
        }

    def get_audit_trail(self, organization_id: str) -> dict[str, Any]:
        self._ensure_loaded()
        history = [
            h.model_dump(mode="json")
            for h in self._repository._decision_history
            if h.organization_id == organization_id
        ]
        history.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
        invs = [
            i.model_dump(mode="json")
            for i in self._repository.list_investigations(organization_id)
        ]
        return {
            "events": history,
            "investigations_count": len(invs),
            "predictions_count": len(self._repository._predictions),
            "model_version": self._classifier.model_version,
            "trained_at": self._metadata.get("trained_at"),
        }

    def _build_grounded_copilot_context(
        self, q: str, organization_id: str
    ) -> tuple[str, str, list[str], str | None]:
        import re

        upper_q = q.upper()
        citations: list[str] = []

        # 1. Case-specific lookup if user mentions a RET-XXXXXXXX ID
        ret_match = re.search(r"\bRET-[A-Z0-9]{8}\b", upper_q)
        if ret_match:
            ret_id = ret_match.group(0)
            try:
                detail = self.get_case_detail(ret_id, organization_id)
                c = detail["case"]
                top_shap = (detail.get("shap_abusive") or {}).get("top_features", [])[:4]
                shap_str = ", ".join(
                    f"{f['feature']}={f['value']} ({f['shap_value']:+.3f})"
                    for f in top_shap
                )
                citations.extend([ret_id, str(c.get("product_id")), str(c.get("customer_id"))])
                answer = (
                    f"Case **{ret_id}** ({c.get('category')} / {c.get('sub_category')}, Rs {c.get('item_price_inr')}): "
                    f"Recommended decision is **{c.get('decision')}** with calibrated abuse probability **{float(c.get('confidence', 0)):.1%}** "
                    f"(top predicted class: `{c.get('predicted_class')}`).\n"
                    f"• Reason text: \"{c.get('customer_reason')}\"\n"
                    f"• Justification: {c.get('justification')}\n"
                    f"• Top live SHAP TreeExplainer drivers: {shap_str or 'N/A'}"
                )
                return answer, "grounded_case_analysis", citations, ret_id
            except ResourceNotFoundError:
                pass

        # 2. Product-specific lookup if user mentions PRD-XXXXXXXX
        prd_match = re.search(r"\bPRD-[A-Z0-9]{8}\b", upper_q)
        if prd_match:
            pid = prd_match.group(0)
            top5 = self._metadata.get("size_chart_top5") or []
            match_t5 = [x for x in top5 if x["product_id"] == pid]
            if match_t5:
                p = match_t5[0]
                citations.append(pid)
                answer = (
                    f"Product **{pid}** ({p['title']}) is **Rank #{p['rank']}** in the Size-Chart Correction Top 5: "
                    f"{int(p['fit_train'])}/{int(p['tot_train'])} training returns ({p['fit_share_train']:.1%}) were genuine fit issues, "
                    f"with {int(p['fit_kw_test'])} fit-keyword returns in test and a size chart deviation of {p['size_chart_abs_dev_cm']:.1f} cm vs sub-category median."
                )
                return answer, "grounded_product_analysis", citations, pid

        # 3. Topic-grounded context from live metadata & metrics
        eval_metrics = self._metadata.get("evaluation_metrics") or {}
        low = q.lower()
        if "size" in low or "chart" in low or "top 5" in low or "fit" in low:
            top5 = self._metadata.get("size_chart_top5") or []
            lines = [
                f"#{p['rank']} `{p['product_id']}` — {p['title']} ({int(p['fit_train'])}/{int(p['tot_train'])} fit returns, {p['size_chart_abs_dev_cm']:.1f} cm size-chart deviation)"
                for p in top5
            ]
            return (
                "Top 5 products causing the most genuine fit-related returns (from `R2_size_chart_top5.csv`):\n" + "\n".join(lines),
                "grounded_size_chart",
                [p["product_id"] for p in top5],
                None,
            )

        if "fair" in low or "bias" in low or "hinglish" in low or "language" in low or "group" in low:
            pairs = eval_metrics.get("fairness_pairs") or {}
            pair_lines = [
                f"• **{k}**: {v['group_a']} ({v['flag_rate_a']:.2%}) vs {v['group_b']} ({v['flag_rate_b']:.2%}) → disparity {v['disparity_ratio']}x (score {v['score']})"
                for k, v in pairs.items()
            ]
            return (
                (
                    f"Temporal validation fairness score is **{eval_metrics.get('fairness_score')}** "
                    f"(effective **{eval_metrics.get('fairness_effective')}**, genuine escalated: {eval_metrics.get('genuine_escalated')}):\n"
                    + "\n".join(pair_lines)
                ),
                "grounded_fairness",
                ["model_metadata.json"],
                None,
            )

        if "cost" in low or "saving" in low or "score" in low or "threshold" in low or "metric" in low:
            cost_info = eval_metrics.get("cost") or {}
            return (
                (
                    f"On the strict May–June 2026 temporal validation split ({self._metadata.get('validation_rows')} returns), "
                    f"the trained CatBoost + multilingual TF-IDF model achieves:\n"
                    f"• **Savings**: {eval_metrics.get('savings')} (cost reduced from {cost_info.get('all_auto_approve_total')} all-approve to {cost_info.get('team_total')})\n"
                    f"• **Primary score (without hidden size-chart truth)**: {eval_metrics.get('primary_score_without_size_chart')} (~{eval_metrics.get('estimated_primary_score_with_size_chart')} with 5/5 size chart)\n"
                    f"• **Calibration**: Brier = {eval_metrics.get('brier')}, ECE = {eval_metrics.get('ece_10_bins')}, Average Precision = {eval_metrics.get('average_precision')}\n"
                    f"• **Cost-optimal thresholds**: `inspect` at P(abusive) >= 0.4167, `escalate` at P(abusive) >= 0.9694 (reflecting the 10:1 wrong-block penalty)."
                ),
                "grounded_metrics",
                ["model_metadata.json"],
                None,
            )

        scored = self._scored_test
        top_flagged = ""
        if scored is not None and len(scored) > 0:
            ex = scored.sort_values("confidence", ascending=False).iloc[0]
            top_flagged = f" Highest-risk test case right now is `{ex['return_id']}` (P(abusive)={ex['confidence']:.2%}, decision={ex['decision']})."
        grounded_context = (
            f"ReturnIQ ({self._classifier.model_version}) is trained on {self._metadata.get('training_rows', 0):,} R2 returns "
            f"and scored {self._metadata.get('test_rows_scored', 0):,} test requests.{top_flagged} "
            f"Validation savings={eval_metrics.get('savings')}, fairness={eval_metrics.get('fairness_score')}, "
            f"Brier={eval_metrics.get('brier')}, ECE={eval_metrics.get('ece_10_bins')}, AP={eval_metrics.get('average_precision')}."
        )
        return grounded_context, "grounded_overview", ["model_metadata.json"], None

    def ask_copilot(
        self,
        question: str,
        organization_id: str,
        model: str | None = None,
    ) -> dict[str, Any]:
        import re

        self._ensure_loaded()
        q = question.strip()
        grounded_text, grounded_mode, citations, required_id = self._build_grounded_copilot_context(
            q, organization_id
        )

        allowed = self._settings.available_llm_models
        model_override = model.strip() if model and model.strip() in allowed else None

        if self._agent._llm.is_configured:
            try:
                turn = self._agent._llm.chat_with_tools(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You are ReturnIQ Copilot for Saffron Retail Group. Answer concisely using ONLY "
                                "the grounded metrics and context provided. Preserve exact RET-* / PRD-* IDs and numbers verbatim, "
                                "and never recommend auto-rejecting customers."
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"Grounded context:\n{grounded_text}\n\nQuestion: {q}",
                        },
                    ],
                    tools=[],
                    model_override=model_override,
                )
                raw_answer = re.sub(r"<think>.*?</think>", "", str(turn.get("content") or ""), flags=re.DOTALL).strip()
                if raw_answer:
                    if required_id and required_id not in raw_answer:
                        raw_answer = f"[{required_id}] {raw_answer}"
                    model_used = str(turn.get("model_used") or model_override or self._settings.llm_model)
                    return {
                        "answer": raw_answer,
                        "mode": f"groq:{model_used}",
                        "model_used": model_used,
                        "citations": citations or ["model_metadata.json", "r2_test_scored.csv"],
                    }
            except Exception as exc:
                logger.warning("Groq copilot request failed, falling back to deterministic summary: %s", exc)

        fallback_answer = (
            f"{grounded_text} "
            "Try asking about a specific case ID (e.g., `RET-...`), product ID (`PRD-...`), fairness metrics, cost savings, or size-chart top 5."
            if grounded_mode == "grounded_overview"
            else grounded_text
        )
        return {
            "answer": fallback_answer,
            "mode": grounded_mode,
            "model_used": None,
            "citations": citations,
        }
