"""Module 6: Product-level return insights analytics."""

from collections import Counter
from datetime import datetime, timezone
from typing import Any

from app.core.constants import RETURN_CLASSES
from app.schemas.api import ProductInsightsResponse


class ProductInsightsAnalyzer:
    """Aggregates historical prediction records to derive product-level return insights."""

    def analyze_product_history(
        self,
        product_id: str,
        records: list[dict[str, Any]],
        request_id: str | None = None,
    ) -> ProductInsightsResponse:
        now = datetime.now(timezone.utc)
        total = len(records)

        if total == 0:
            return ProductInsightsResponse(
                product_id=product_id,
                insight_status="no_history",
                data_sufficiency="insufficient_data",
                total_analyzed_returns=0,
                class_distribution={cls: 0 for cls in RETURN_CLASSES},
                average_abuse_probability=None,
                dominant_genuine_issue=None,
                quality_defect_share=None,
                fit_issue_share=None,
                wrong_item_share=None,
                abusive_signal_share=None,
                top_nlp_themes=[],
                recommended_product_actions=[],
                notes=(
                    "No analyzed return predictions exist yet for this product_id. "
                    "TrueClaim does not fabricate product insights without historical records."
                ),
                generated_at=now,
                request_id=request_id,
            )

        class_counts: Counter[str] = Counter({cls: 0 for cls in RETURN_CLASSES})
        abuse_probs: list[float] = []
        themes: Counter[str] = Counter()

        for rec in records:
            pred_cls = rec.get("predicted_class")
            if pred_cls in class_counts:
                class_counts[pred_cls] += 1

            probs = rec.get("class_probabilities") or {}
            if isinstance(probs, dict) and "abusive" in probs and probs["abusive"] is not None:
                abuse_probs.append(float(probs["abusive"]))

            nlp = rec.get("nlp_findings") or {}
            theme = nlp.get("inferred_reason_theme") if isinstance(nlp, dict) else None
            if theme:
                themes[str(theme)] += 1

        classified_total = sum(class_counts.values())
        quality_share = round(class_counts["genuine_quality"] / classified_total, 4) if classified_total else None
        fit_share = round(class_counts["genuine_fit"] / classified_total, 4) if classified_total else None
        wrong_share = round(class_counts["genuine_wrong_item"] / classified_total, 4) if classified_total else None
        abuse_share = round(class_counts["abusive"] / classified_total, 4) if classified_total else None

        genuine_counts = {
            "genuine_quality": class_counts["genuine_quality"],
            "genuine_fit": class_counts["genuine_fit"],
            "genuine_wrong_item": class_counts["genuine_wrong_item"],
        }
        dominant_genuine = (
            max(genuine_counts.items(), key=lambda x: x[1])[0]
            if sum(genuine_counts.values()) > 0
            else None
        )

        actions: list[str] = []
        if fit_share is not None and fit_share >= 0.35:
            actions.append("Review sizing chart, fit guidance, and customer fit feedback on PDP.")
        if quality_share is not None and quality_share >= 0.30:
            actions.append("Initiate supplier quality control and packaging inspection.")
        if wrong_share is not None and wrong_share >= 0.25:
            actions.append("Audit warehouse SKU barcode mapping and pick-pack verification.")
        if not actions:
            actions.append("Continue monitoring return distribution; no single systemic spike detected.")

        sufficiency = "sufficient" if total >= 5 else "limited_sample"
        avg_abuse = round(sum(abuse_probs) / len(abuse_probs), 4) if abuse_probs else None

        return ProductInsightsResponse(
            product_id=product_id,
            insight_status="computed",
            data_sufficiency=sufficiency,
            total_analyzed_returns=total,
            class_distribution=dict(class_counts),
            average_abuse_probability=avg_abuse,
            dominant_genuine_issue=dominant_genuine,
            quality_defect_share=quality_share,
            fit_issue_share=fit_share,
            wrong_item_share=wrong_share,
            abusive_signal_share=abuse_share,
            top_nlp_themes=[t for t, _ in themes.most_common(3)],
            recommended_product_actions=actions,
            notes=f"Aggregated from {total} analyzed return record(s).",
            generated_at=now,
            request_id=request_id,
        )
