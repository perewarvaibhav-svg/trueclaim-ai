"""Module C: Fairness & False-Positive Intelligence analytics."""

from collections import defaultdict
from datetime import datetime, timezone

from app.db.models import FairnessOutcomeModel
from app.schemas.expansion import FairnessReportResponse, SegmentFairnessMetric


class FairnessIntelligenceAnalyzer:
    """Computes false-positive rates, precision/recall, and segmented fairness disparities.

    Strictly operates on verified human-review outcomes (`FairnessOutcomeModel`).
    Never fabricates model accuracy or fairness metrics when outcomes are missing.
    """

    def compute_report(
        self,
        organization_id: str,
        outcomes: list[FairnessOutcomeModel],
        request_id: str | None = None,
    ) -> FairnessReportResponse:
        now = datetime.now(timezone.utc)
        total = len(outcomes)
        synthetic_count = sum(1 for o in outcomes if o.is_synthetic)

        if total == 0:
            return FairnessReportResponse(
                organization_id=organization_id,
                status="insufficient_outcome_data",
                total_reviewed_cases=0,
                synthetic_cases_count=0,
                overall_accuracy=None,
                overall_false_positive_rate=None,
                overall_precision_abusive=None,
                overall_recall_abusive=None,
                false_positive_prediction_ids=[],
                max_fpr_disparity_by_customer_segment=None,
                segment_metrics=[],
                alerts=[],
                notes=(
                    "No human-reviewed ground-truth outcomes have been recorded yet. "
                    "TrueClaim does not fabricate fairness or accuracy metrics without outcomes."
                ),
                generated_at=now,
                request_id=request_id,
            )

        correct_class_count = 0
        tp = fp = tn = fn = 0
        fp_ids: list[str] = []

        for o in outcomes:
            actual_is_abusive = o.actual_outcome == "abusive"
            flagged_suspicious = (
                o.predicted_class == "abusive" or o.recommended_action == "escalate"
            )
            if o.predicted_class is not None and o.predicted_class == o.actual_outcome:
                correct_class_count += 1

            if flagged_suspicious and actual_is_abusive:
                tp += 1
            elif flagged_suspicious and not actual_is_abusive:
                fp += 1
                fp_ids.append(o.prediction_id)
            elif not flagged_suspicious and actual_is_abusive:
                fn += 1
            else:
                tn += 1

        overall_acc = round(correct_class_count / total, 4)
        overall_fpr = round(fp / (fp + tn), 4) if (fp + tn) > 0 else None
        overall_prec = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
        overall_rec = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None

        # Compute segmented fairness slices
        segment_metrics: list[SegmentFairnessMetric] = []
        customer_seg_fprs: list[float] = []

        for dim_name, extractor in (
            ("customer_segment", lambda x: x.customer_segment),
            ("return_category", lambda x: x.return_category),
            ("return_channel", lambda x: x.return_channel),
            ("language", lambda x: x.language),
        ):
            grouped: dict[str, list[FairnessOutcomeModel]] = defaultdict(list)
            for item in outcomes:
                grouped[extractor(item)].append(item)

            for seg_val, rows in sorted(grouped.items()):
                s_tp = s_fp = s_tn = s_fn = 0
                for r in rows:
                    act_ab = r.actual_outcome == "abusive"
                    flg = r.predicted_class == "abusive" or r.recommended_action == "escalate"
                    if flg and act_ab:
                        s_tp += 1
                    elif flg and not act_ab:
                        s_fp += 1
                    elif not flg and act_ab:
                        s_fn += 1
                    else:
                        s_tn += 1
                s_fpr = round(s_fp / (s_fp + s_tn), 4) if (s_fp + s_tn) > 0 else None
                s_prec = round(s_tp / (s_tp + s_fp), 4) if (s_tp + s_fp) > 0 else None
                s_rec = round(s_tp / (s_tp + s_fn), 4) if (s_tp + s_fn) > 0 else None
                if dim_name == "customer_segment" and s_fpr is not None:
                    customer_seg_fprs.append(s_fpr)

                segment_metrics.append(
                    SegmentFairnessMetric(
                        dimension=dim_name,
                        segment_value=seg_val,
                        total_cases=len(rows),
                        actual_genuine_cases=s_fp + s_tn,
                        actual_abusive_cases=s_tp + s_fn,
                        false_positives=s_fp,
                        false_negatives=s_fn,
                        false_positive_rate=s_fpr,
                        precision_abusive=s_prec,
                        recall_abusive=s_rec,
                    )
                )

        max_disparity = (
            round(max(customer_seg_fprs) - min(customer_seg_fprs), 4)
            if len(customer_seg_fprs) >= 2
            else 0.0 if len(customer_seg_fprs) == 1 else None
        )

        alerts: list[str] = []
        if overall_fpr is not None and overall_fpr > 0.15:
            alerts.append(
                f"Overall false-positive rate ({overall_fpr:.1%}) exceeds 15% threshold; "
                "review escalation thresholds and genuine customer misflags."
            )
        if max_disparity is not None and max_disparity > 0.15:
            alerts.append(
                f"False-positive rate disparity across customer segments is {max_disparity:.1%}; "
                "investigate segment-level bias."
            )
        if synthetic_count > 0:
            alerts.append(
                f"Dataset includes {synthetic_count} synthetic/test outcome record(s); "
                "separate synthetic validation from live production metrics."
            )

        return FairnessReportResponse(
            organization_id=organization_id,
            status="computed",
            total_reviewed_cases=total,
            synthetic_cases_count=synthetic_count,
            overall_accuracy=overall_acc,
            overall_false_positive_rate=overall_fpr,
            overall_precision_abusive=overall_prec,
            overall_recall_abusive=overall_rec,
            false_positive_prediction_ids=fp_ids,
            max_fpr_disparity_by_customer_segment=max_disparity,
            segment_metrics=segment_metrics,
            alerts=alerts,
            notes=f"Computed from {total} verified human-review outcome(s).",
            generated_at=now,
            request_id=request_id,
        )
