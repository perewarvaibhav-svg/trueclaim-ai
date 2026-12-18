"""Module D: Adaptive Evidence Collection engine."""

from app.db.models import EvidenceRecordModel, EvidenceType, InvestigationReportModel
from app.schemas.expansion import EvidenceRecommendationItem
from app.schemas.prediction import PredictionAnalyzeResponse
from app.schemas.return_data import ReturnAnalysisPayload


class AdaptiveEvidenceEngine:
    """Determines required additional evidence from return reason, AI signals, and existing chain."""

    def recommend(
        self,
        return_id: str,
        payload: ReturnAnalysisPayload | None,
        prediction: PredictionAnalyzeResponse | None,
        existing_evidence: list[EvidenceRecordModel],
        latest_report: InvestigationReportModel | None = None,
    ) -> tuple[list[EvidenceRecommendationItem], str]:
        collected_types = {ev.evidence_type for ev in existing_evidence}
        recommendations: list[EvidenceRecommendationItem] = []

        reason_code = (
            payload.return_request.reason_code.lower()
            if payload is not None
            else "unknown"
        )
        claimed_condition = (
            payload.return_request.claimed_condition.lower()
            if payload is not None
            else "unknown"
        )
        photos_count = payload.return_request.evidence_photos_count if payload is not None else 0
        fragile = payload.product.fragile if payload is not None else False
        high_value = payload.product.is_high_value_item if payload is not None else False
        pre_delivery = (
            payload is not None
            and payload.order.delivered_at is not None
            and payload.return_request.requested_at < payload.order.delivered_at
        )

        abusive_prob = (
            prediction.class_probabilities.abusive
            if prediction and prediction.class_probabilities
            else 0.0
        )
        predicted_cls = (
            prediction.predicted_class.value
            if prediction and prediction.predicted_class
            else None
        )
        recommended_action = (
            prediction.recommended_action.value
            if prediction and prediction.recommended_action
            else None
        )

        def _add(
            ev_type: EvidenceType,
            priority: str,
            rationale: str,
            instructions: str,
        ) -> None:
            if any(r.evidence_type == ev_type for r in recommendations):
                return
            recommendations.append(
                EvidenceRecommendationItem(
                    evidence_type=ev_type,
                    priority=priority,  # type: ignore[arg-type]
                    rationale=rationale,
                    instructions=instructions,
                    already_collected=(ev_type in collected_types),
                )
            )

        # 1. Quality / damage claims without photo evidence
        if (
            any(k in reason_code for k in ("defect", "damag", "quality", "broken"))
            or claimed_condition in ("defective", "damaged")
            or predicted_cls == "genuine_quality"
        ) and photos_count == 0:
            _add(
                EvidenceType.PRODUCT_PHOTO,
                "high",
                "Quality/damage claim submitted with zero supporting product photographs.",
                "Request clear close-up photograph of the reported defect and product tag/SKU.",
            )

        if fragile or "transit" in reason_code or "damag" in reason_code:
            _add(
                EvidenceType.PACKAGING_PHOTO,
                "medium",
                "Fragile or transit-damage return benefits from outer packaging verification.",
                "Request photograph of shipping carton/label and internal protective packaging.",
            )

        # 2. Wrong item claims
        if "wrong" in reason_code or claimed_condition == "wrong_item" or predicted_cls == "genuine_wrong_item":
            _add(
                EvidenceType.PRODUCT_PHOTO,
                "high",
                "Wrong-item claim requires visual verification of received SKU/barcode.",
                "Request photo showing the received item alongside packing slip or barcode label.",
            )
            _add(
                EvidenceType.WAREHOUSE_INSPECTION,
                "medium",
                "Cross-check fulfillment pick-pack weight and scan logs for SKU mismatch.",
                "Attach warehouse outbound scan/weight log for this order item.",
            )

        # 3. High-risk / abusive signals / pre-delivery / high-value items
        if abusive_prob >= 0.35 or recommended_action in ("inspect", "escalate") or pre_delivery:
            _add(
                EvidenceType.DELIVERY_RECORD,
                "high",
                "Elevated risk score or delivery-timing discrepancy requires carrier confirmation.",
                "Retrieve carrier proof-of-delivery (POD), transit weight, and timestamp log.",
            )
            _add(
                EvidenceType.WAREHOUSE_INSPECTION,
                "high",
                "Return routed for physical inspection upon warehouse receipt.",
                "Complete inbound condition grading, serial check, and weight comparison.",
            )

        if high_value and EvidenceType.SERIAL_VERIFICATION not in collected_types:
            _add(
                EvidenceType.SERIAL_VERIFICATION,
                "medium",
                "High-value item return should verify serial/IMEI/authenticity identifier.",
                "Record serial number or authenticity tag check during inbound inspection.",
            )

        # 4. Incorporate investigation report gaps if present
        if latest_report and latest_report.evidence_gaps:
            for gap in latest_report.evidence_gaps:
                low_gap = gap.lower()
                if "delivery" in low_gap or "carrier" in low_gap:
                    _add(
                        EvidenceType.CARRIER_POD,
                        "high",
                        f"Investigation identified evidence gap: {gap}",
                        "Obtain carrier signed proof of delivery and weight scan.",
                    )
                elif "photo" in low_gap:
                    _add(
                        EvidenceType.PRODUCT_PHOTO,
                        "high",
                        f"Investigation identified evidence gap: {gap}",
                        "Collect high-resolution product photograph from customer or warehouse.",
                    )

        pending_needed = [r for r in recommendations if not r.already_collected]
        if not recommendations:
            summary = (
                f"No additional burdensome evidence required for return '{return_id}' "
                "(low-risk fit/routine profile)."
            )
        elif not pending_needed:
            summary = (
                f"All {len(recommendations)} recommended evidence item(s) for return '{return_id}' "
                "have already been collected."
            )
        else:
            summary = (
                f"Identified {len(pending_needed)} missing evidence item(s) out of "
                f"{len(recommendations)} recommended for return '{return_id}'."
            )

        return recommendations, summary
