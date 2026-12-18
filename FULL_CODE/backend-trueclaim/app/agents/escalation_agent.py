"""Stage-2 n8n Workflow Parser & Escalate Automation AI Agent.

Thoroughly re-evaluates returns flagged for 'escalate' by Stage-1, inspects every
reason why escalation triggered, and outputs an explicit Stage-2 decision:
- 'reject' ONLY when clear, multi-signal abuse is confirmed,
- 'accept' when the customer grievance is genuine or plausibly true ('maybe true').
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import TYPE_CHECKING, Any

from app.agents.investigation_agent import ExternalLLMClient, _safe_parse_llm_json
from app.core.config import Settings
from app.core.exceptions import DataValidationError
from app.core.logging import get_logger
from app.db.models import (
    AgentExecutionMode,
    InspectionOutcome,
    InvestigationReportModel,
    Stage2EscalationVerdict,
)
from app.ml.adaptive_evidence import AdaptiveEvidenceEngine
from app.ml.counterfactual import CounterfactualAnalyzer
from app.ml.product_insights import ProductInsightsAnalyzer
from app.schemas.escalations import EscalationCheckItem, N8nWorkflowNodeSummary
from app.schemas.prediction import PredictionAnalyzeResponse
from app.schemas.return_data import ReturnAnalysisPayload

if TYPE_CHECKING:
    from app.services.persistence import PredictionAndIntegrationRepository
    from app.services.r2_workspace_service import R2WorkspaceService


logger = get_logger(__name__)


@dataclass(frozen=True)
class ParsedN8nWorkflow:
    """Normalized workflow structure extracted from an n8n-exported JSON file."""

    workflow_json: dict[str, Any]
    external_workflow_id: str | None
    name: str
    active: bool
    node_count: int
    trigger_nodes: list[str]
    ai_agent_nodes: list[str]
    llm_nodes: list[str]
    decision_nodes: list[str]
    http_endpoints: list[str]
    pinned_return_ids: list[str]
    pinned_items: list[dict[str, Any]]
    agent_prompts: list[str]
    parsed_nodes: list[N8nWorkflowNodeSummary]
    workflow_sha256: str
    summary: str
    warnings: list[str]


@dataclass(frozen=True)
class EscalationAutomationOutput:
    """Structured Stage-2 verification verdict and audit trace."""

    verdict: Stage2EscalationVerdict
    verdict_confidence: float
    is_maybe_true: bool
    is_confirmed_abusive: bool
    why_escalated: list[str]
    thorough_checks: list[EscalationCheckItem]
    supporting_abuse_points: list[str]
    accept_plausibility_points: list[str]
    reasoning_summary: str
    counterfactual_flipped: bool
    agent_execution_mode: AgentExecutionMode
    llm_provider: str | None
    llm_model: str | None
    raw_findings: dict[str, Any]


def _classify_n8n_node_type(node_type: str) -> str:
    low = node_type.lower()
    if any(k in low for k in ("webhook", "trigger")):
        return "trigger"
    if any(k in low for k in ("langchain.agent", ".agent", "aiagent", "chainllm", "assistant")):
        return "ai_agent"
    if any(k in low for k in ("lmchat", "openai", "groq", "anthropic", "gemini", "ollama")):
        return "llm_model"
    if low.endswith(".if") or ".if" in low or low.endswith(".switch") or ".switch" in low or "filter" in low:
        return "decision"
    if "httprequest" in low:
        return "http"
    if any(k in low for k in (".code", ".function", ".set")):
        return "code"
    return "other"


def _extract_item_dict(raw_item: Any) -> dict[str, Any] | None:
    if isinstance(raw_item, dict):
        inner = raw_item.get("json")
        return inner if isinstance(inner, dict) else raw_item
    return None


def extract_items_from_n8n_data(raw_data: Any) -> list[dict[str, Any]]:
    """Normalize n8n node output items (`{json: ...}`, `[...]`, `{items: [...]}`) into plain dicts."""
    if raw_data is None:
        return []
    if isinstance(raw_data, list):
        out: list[dict[str, Any]] = []
        for entry in raw_data:
            d = _extract_item_dict(entry)
            if d is not None:
                out.append(d)
        return out
    if isinstance(raw_data, dict):
        for container_key in ("items", "data", "records"):
            nested = raw_data.get(container_key)
            if isinstance(nested, list):
                return extract_items_from_n8n_data(nested)
        item = _extract_item_dict(raw_data)
        return [item] if item is not None else []
    return []


def parse_n8n_workflow_export(raw_input: dict[str, Any] | list[Any]) -> ParsedN8nWorkflow:
    """Validate and extract triggers, AI/LLM nodes, branches, HTTP endpoints, and pinData from n8n JSON."""
    workflow_obj: dict[str, Any] | None = None
    if isinstance(raw_input, list):
        for item in raw_input:
            if isinstance(item, dict) and ("nodes" in item or "workflow" in item):
                workflow_obj = item
                break
    elif isinstance(raw_input, dict):
        if isinstance(raw_input.get("workflow"), dict):
            workflow_obj = raw_input["workflow"]
        else:
            workflow_obj = raw_input

    if not isinstance(workflow_obj, dict) or not isinstance(workflow_obj.get("nodes"), list):
        raise DataValidationError(
            "Invalid n8n exported JSON: expected a workflow object (or single-item array) containing a 'nodes' list."
        )

    nodes_raw = workflow_obj["nodes"]
    connections = workflow_obj.get("connections")
    if connections is not None and not isinstance(connections, dict):
        raise DataValidationError("Invalid n8n exported JSON: 'connections' must be an object.")

    name = str(workflow_obj.get("name") or "Untitled n8n Escalate Workflow").strip()
    ext_id = str(workflow_obj["id"]).strip() if workflow_obj.get("id") is not None else None
    active = bool(workflow_obj.get("active", False))

    trigger_nodes: list[str] = []
    ai_agent_nodes: list[str] = []
    llm_nodes: list[str] = []
    decision_nodes: list[str] = []
    http_endpoints: list[str] = []
    agent_prompts: list[str] = []
    parsed_nodes: list[N8nWorkflowNodeSummary] = []

    for idx, node in enumerate(nodes_raw):
        if not isinstance(node, dict):
            continue
        node_name = str(node.get("name") or f"Node_{idx + 1}")
        node_type = str(node.get("type") or "unknown")
        params = node.get("parameters") if isinstance(node.get("parameters"), dict) else {}
        cat = _classify_n8n_node_type(node_type)

        webhook_path = str(params["path"]) if params.get("path") else None
        http_url = str(params["url"]) if params.get("url") else None
        model_hint_raw = (
            params.get("model")
            or params.get("modelId")
            or (params.get("options", {}) if isinstance(params.get("options"), dict) else {}).get("model")
        )
        if isinstance(model_hint_raw, dict):
            model_hint_raw = model_hint_raw.get("value") or model_hint_raw.get("mode")
        model_hint = str(model_hint_raw) if model_hint_raw else None

        if cat == "trigger":
            trigger_nodes.append(node_name)
        elif cat == "ai_agent":
            ai_agent_nodes.append(node_name)
        elif cat == "llm_model":
            llm_nodes.append(node_name)
        elif cat == "decision":
            decision_nodes.append(node_name)

        if http_url and http_url not in http_endpoints:
            http_endpoints.append(http_url)

        opts = params.get("options") if isinstance(params.get("options"), dict) else {}
        for p_txt in (params.get("text"), opts.get("systemMessage"), params.get("prompt")):
            if isinstance(p_txt, str) and p_txt.strip():
                agent_prompts.append(f"[{node_name}] {p_txt.strip()[:800]}")

        parsed_nodes.append(
            N8nWorkflowNodeSummary(
                name=node_name,
                node_type=node_type,
                category=cat,  # type: ignore[arg-type]
                webhook_path=webhook_path,
                http_url=http_url,
                model_hint=model_hint,
            )
        )

    # Extract pinned sample return cases from n8n pinData
    pinned_items: list[dict[str, Any]] = []
    pinned_return_ids: list[str] = []
    pin_data = workflow_obj.get("pinData")
    if isinstance(pin_data, dict):
        for _node_key, entries in pin_data.items():
            for item in extract_items_from_n8n_data(entries):
                pinned_items.append(item)
                rid = item.get("return_id") or item.get("returnId")
                if not rid and isinstance(item.get("return_request"), dict):
                    rid = item["return_request"].get("return_id")
                if rid and str(rid) not in pinned_return_ids:
                    pinned_return_ids.append(str(rid))

    warnings: list[str] = []
    if not nodes_raw:
        warnings.append("Workflow contains zero nodes.")
    if not trigger_nodes:
        warnings.append("No Webhook or Trigger node detected in n8n workflow.")
    if not ai_agent_nodes and not llm_nodes:
        warnings.append("No LangChain AI Agent or LLM node detected; Stage-2 backend AI agent will run directly.")
    if not decision_nodes:
        warnings.append("No IF/Switch routing node detected; verify reject vs accept branch mapping in n8n.")

    sha256 = hashlib.sha256(
        json.dumps(workflow_obj, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    summary = (
        f"Parsed n8n workflow '{name}' ({len(parsed_nodes)} node(s): "
        f"{len(trigger_nodes)} trigger, {len(ai_agent_nodes)} agent, {len(llm_nodes)} LLM, "
        f"{len(decision_nodes)} routing branch node(s); {len(pinned_return_ids)} pinned return case(s))."
    )

    return ParsedN8nWorkflow(
        workflow_json=workflow_obj,
        external_workflow_id=ext_id,
        name=name,
        active=active,
        node_count=len(parsed_nodes),
        trigger_nodes=trigger_nodes,
        ai_agent_nodes=ai_agent_nodes,
        llm_nodes=llm_nodes,
        decision_nodes=decision_nodes,
        http_endpoints=http_endpoints,
        pinned_return_ids=pinned_return_ids,
        pinned_items=pinned_items,
        agent_prompts=agent_prompts,
        parsed_nodes=parsed_nodes,
        workflow_sha256=sha256,
        summary=summary,
        warnings=warnings,
    )


class EscalationAutomationAgent:
    """Second AI Agent specifically verifying Stage-1 'escalate' returns for reject vs accept automation."""

    def __init__(
        self,
        settings: Settings,
        repository: "PredictionAndIntegrationRepository",
        product_analyzer: ProductInsightsAnalyzer,
        adaptive_evidence: AdaptiveEvidenceEngine,
        counterfactual_analyzer: CounterfactualAnalyzer,
        r2_workspace_service: "R2WorkspaceService | None" = None,
        llm_client: ExternalLLMClient | None = None,
    ) -> None:
        self._settings = settings
        self._repository = repository
        self._product_analyzer = product_analyzer
        self._adaptive_evidence = adaptive_evidence
        self._counterfactual = counterfactual_analyzer
        self._r2_workspace = r2_workspace_service
        self._llm = llm_client or ExternalLLMClient(settings)

    def evaluate(
        self,
        organization_id: str,
        return_id: str,
        trigger_reason: str,
        prediction: PredictionAnalyzeResponse | None,
        payload: ReturnAnalysisPayload | None,
        stage1_report: InvestigationReportModel | None = None,
        n8n_workflow: ParsedN8nWorkflow | None = None,
        n8n_extra_context: dict[str, Any] | None = None,
    ) -> EscalationAutomationOutput:
        checks, ctx = self._run_thorough_checks(
            organization_id=organization_id,
            return_id=return_id,
            prediction=prediction,
            payload=payload,
            stage1_report=stage1_report,
            n8n_extra_context=n8n_extra_context,
        )

        # Deterministic baseline evaluation (strictly protects 'maybe true' genuine claims)
        det = self._deterministic_verdict(checks=checks, ctx=ctx)

        llm_error: str | None = None
        if self._llm.is_configured:
            try:
                return self._run_llm_auditor(
                    return_id=return_id,
                    trigger_reason=trigger_reason,
                    checks=checks,
                    ctx=ctx,
                    baseline=det,
                    n8n_workflow=n8n_workflow,
                )
            except Exception as exc:
                llm_error = str(exc)[:300]
                logger.warning(
                    "Stage-2 Escalate LLM failed for '%s', using thorough deterministic verdict: %s",
                    return_id,
                    exc,
                )

        mode = (
            AgentExecutionMode.MOCK_DEVELOPMENT
            if self._settings.is_mock_mode
            else AgentExecutionMode.LLM_NOT_CONFIGURED
        )
        raw_findings = dict(ctx)
        reasoning_summary = det["reasoning_summary"]
        if llm_error is not None:
            raw_findings["llm_attempted"] = True
            raw_findings["llm_fallback_used"] = True
            raw_findings["llm_error"] = llm_error
            reasoning_summary = (
                f"{reasoning_summary} [Note: external LLM provider '{self._settings.llm_provider}' "
                "failed; deterministic Stage-2 verification applied.]"
            )

        return EscalationAutomationOutput(
            verdict=det["verdict"],
            verdict_confidence=det["verdict_confidence"],
            is_maybe_true=det["is_maybe_true"],
            is_confirmed_abusive=det["is_confirmed_abusive"],
            why_escalated=ctx["why_escalated"],
            thorough_checks=checks,
            supporting_abuse_points=ctx["abuse_points"],
            accept_plausibility_points=ctx["accept_points"],
            reasoning_summary=reasoning_summary,
            counterfactual_flipped=ctx["counterfactual_flipped"],
            agent_execution_mode=mode,
            llm_provider=self._settings.llm_provider if mode == AgentExecutionMode.LLM_NOT_CONFIGURED else "mock_development",
            llm_model=self._settings.llm_model if mode == AgentExecutionMode.LLM_NOT_CONFIGURED else "deterministic-stage2-auditor",
            raw_findings=raw_findings,
        )

    def _run_thorough_checks(
        self,
        organization_id: str,
        return_id: str,
        prediction: PredictionAnalyzeResponse | None,
        payload: ReturnAnalysisPayload | None,
        stage1_report: InvestigationReportModel | None,
        n8n_extra_context: dict[str, Any] | None,
    ) -> tuple[list[EscalationCheckItem], dict[str, Any]]:
        checks: list[EscalationCheckItem] = []
        why_escalated: list[str] = []
        abuse_points: list[str] = []
        accept_points: list[str] = []

        # 1. Stage-1 escalation audit & SHAP risk drivers
        abuse_prob = (
            float(prediction.class_probabilities.abusive)
            if prediction and prediction.class_probabilities
            else None
        )
        stage1_action = (
            prediction.recommended_action.value
            if prediction and prediction.recommended_action
            else "unknown"
        )
        pred_cls = (
            prediction.predicted_class.value
            if prediction and prediction.predicted_class
            else "unknown"
        )
        pos_shap = (
            [f for f in prediction.shap_explanations.top_features if f.shap_value > 0][:5]
            if prediction
            else []
        )
        neg_shap = (
            [f for f in prediction.shap_explanations.top_features if f.shap_value < 0][:3]
            if prediction
            else []
        )

        if prediction is not None:
            prob_txt = f"{abuse_prob:.2%}" if abuse_prob is not None else "N/A"
            why_escalated.append(
                f"Stage-1 action='{stage1_action}' (class='{pred_cls}', calibrated P(abusive)={prob_txt})."
            )
            for feat in pos_shap:
                why_escalated.append(
                    f"SHAP driver {feat.feature}={feat.value} increased P(abusive) by +{feat.shap_value:.3f}."
                )
            for ind in prediction.risk_indicators:
                why_escalated.append(f"[{ind.severity}] {ind.code}: {ind.description}")

            if abuse_prob is not None and abuse_prob >= 0.85:
                abuse_points.append(f"High calibrated P(abusive)={abuse_prob:.2%}.")
                checks.append(
                    EscalationCheckItem(
                        check_name="stage1_probability_and_shap",
                        favors="reject",
                        finding=f"P(abusive)={abuse_prob:.2%} with {len(pos_shap)} positive SHAP driver(s).",
                    )
                )
            else:
                accept_points.append(
                    f"Stage-1 P(abusive)={prob_txt} is below high-certainty confirmation threshold (0.85)."
                )
                checks.append(
                    EscalationCheckItem(
                        check_name="stage1_probability_and_shap",
                        favors="accept" if (abuse_prob is not None and abuse_prob < 0.65) else "neutral",
                        finding=f"Stage-1 action={stage1_action}, P(abusive)={prob_txt}; not conclusively abusive.",
                    )
                )

            if neg_shap:
                mit_txt = ", ".join(f"{f.feature}={f.value} ({f.shap_value:+.3f})" for f in neg_shap)
                accept_points.append(f"Mitigating SHAP drivers push toward genuine: {mit_txt}.")
        else:
            checks.append(
                EscalationCheckItem(
                    check_name="stage1_probability_and_shap",
                    status="warning",
                    favors="accept",
                    finding="No Stage-1 prediction probabilities available; insufficient basis for automatic rejection.",
                )
            )
            accept_points.append("Missing Stage-1 prediction artifacts prevents automated rejection.")

        # 2. Multilingual NLP & claim consistency check
        nlp_genuine_max = 0.0
        nlp_theme = "unknown"
        if prediction is not None:
            nlp = prediction.nlp_findings
            nlp_theme = nlp.inferred_reason_theme or "unknown"
            if nlp.class_signal_scores is not None:
                nlp_genuine_max = max(
                    nlp.class_signal_scores.genuine_quality,
                    nlp.class_signal_scores.genuine_fit,
                    nlp.class_signal_scores.genuine_wrong_item,
                )
            if nlp_theme in {"genuine_fit", "genuine_quality", "genuine_wrong_item"} and nlp_genuine_max >= 0.45:
                accept_points.append(
                    f"Complaint text NLP points to genuine issue '{nlp_theme}' (signal={nlp_genuine_max:.2%})."
                )
                checks.append(
                    EscalationCheckItem(
                        check_name="multilingual_nlp_claim_intent",
                        favors="accept",
                        finding=f"NLP scores genuine intent '{nlp_theme}' at {nlp_genuine_max:.2%}; grief may be real.",
                    )
                )
            elif nlp.class_signal_scores and nlp.class_signal_scores.abusive >= 0.60:
                abuse_points.append(
                    f"Complaint NLP text strongly matches abusive claim pattern ({nlp.class_signal_scores.abusive:.2%})."
                )
                checks.append(
                    EscalationCheckItem(
                        check_name="multilingual_nlp_claim_intent",
                        favors="reject",
                        finding=f"NLP abusive signal={nlp.class_signal_scores.abusive:.2%}.",
                    )
                )
            else:
                checks.append(
                    EscalationCheckItem(
                        check_name="multilingual_nlp_claim_intent",
                        favors="neutral",
                        finding=f"NLP theme='{nlp_theme}', max genuine text signal={nlp_genuine_max:.2%}.",
                    )
                )

        # 3. Customer history & repeated pattern check
        severe_abuse_signals = 0
        if payload is not None:
            rr = payload.return_request
            cust = payload.customer
            if cust.prior_abusive_flags > 0:
                severe_abuse_signals += 1
                abuse_points.append(f"Customer has {cust.prior_abusive_flags} prior abusive flag(s).")
            if cust.chargeback_count > 0:
                severe_abuse_signals += 1
                abuse_points.append(f"Customer has {cust.chargeback_count} prior payment chargeback(s).")
            if rr.cust_same_text_before >= 1 or rr.cust_max_text_sim_before >= 0.90:
                severe_abuse_signals += 1
                abuse_points.append(
                    f"High text repetition (same_text_before={rr.cust_same_text_before}, "
                    f"max_sim={rr.cust_max_text_sim_before:.2f})."
                )
            if rr.cust_prior_late_returns >= 2 or (rr.days_since_delivery or 0) >= 14:
                severe_abuse_signals += 1
                abuse_points.append(
                    f"Late return pattern (days_since_delivery={rr.days_since_delivery}, "
                    f"prior_late={rr.cust_prior_late_returns})."
                )

            if cust.prior_abusive_flags == 0 and cust.chargeback_count == 0 and rr.cust_same_text_before == 0:
                accept_points.append(
                    "Customer has zero prior abusive flags, zero chargebacks, and no exact repeated complaint text."
                )

            checks.append(
                EscalationCheckItem(
                    check_name="customer_behaviour_and_repetition",
                    favors="reject" if severe_abuse_signals >= 2 else ("accept" if severe_abuse_signals == 0 else "neutral"),
                    finding=(
                        f"prior_flags={cust.prior_abusive_flags}, chargebacks={cust.chargeback_count}, "
                        f"returns={cust.total_returns_count}/{cust.total_orders_count}, "
                        f"text_sim={rr.cust_max_text_sim_before:.2f}."
                    ),
                )
            )

        # 4. Product history & size-chart deviation check
        product_favors_accept = False
        if payload is not None:
            pid = payload.product.product_id
            rows = self._repository.list_predictions_for_product(pid)
            if not rows and self._r2_workspace is not None:
                rows = self._r2_workspace.get_product_records(pid)
            ins = self._product_analyzer.analyze_product_history(pid, rows)
            sc_dev = payload.product.size_chart_mean_dev_cm
            if (
                (ins.fit_issue_share is not None and ins.fit_issue_share >= 0.40)
                or (ins.quality_defect_share is not None and ins.quality_defect_share >= 0.35)
                or (ins.wrong_item_share is not None and ins.wrong_item_share >= 0.30)
                or (sc_dev is not None and abs(sc_dev) >= 2.0)
            ):
                product_favors_accept = True
                accept_points.append(
                    f"Product {pid} exhibits genuine SKU issue rate (fit={ins.fit_issue_share}, "
                    f"quality={ins.quality_defect_share}, wrong_item={ins.wrong_item_share}, size_dev={sc_dev})."
                )
            checks.append(
                EscalationCheckItem(
                    check_name="product_defect_and_size_chart",
                    favors="accept" if product_favors_accept else "neutral",
                    finding=(
                        f"SKU {pid}: analyzed={ins.total_analyzed_returns}, dominant={ins.dominant_genuine_issue}, "
                        f"size_dev_cm={sc_dev}."
                    ),
                )
            )

        # 5. Chain-of-custody evidence & warehouse inspection check
        evidence = self._repository.list_evidence_for_return(return_id, organization_id)
        contradicts_claim = any(e.inspection_outcome == InspectionOutcome.CONTRADICTS_CLAIM for e in evidence)
        supports_claim = any(
            e.inspection_outcome in (InspectionOutcome.SUPPORTS_CLAIM, InspectionOutcome.VERIFIED)
            for e in evidence
        )
        if contradicts_claim:
            abuse_points.append("Warehouse/custody evidence contradicts customer's return claim.")
            checks.append(
                EscalationCheckItem(
                    check_name="evidence_chain_verification",
                    favors="reject",
                    finding=f"Found contradicting physical inspection evidence across {len(evidence)} record(s).",
                )
            )
        elif supports_claim:
            accept_points.append("Physical/supporting evidence verifies or supports customer's claim.")
            checks.append(
                EscalationCheckItem(
                    check_name="evidence_chain_verification",
                    favors="accept",
                    finding=f"Supporting/verified evidence present across {len(evidence)} record(s).",
                )
            )
        else:
            checks.append(
                EscalationCheckItem(
                    check_name="evidence_chain_verification",
                    favors="neutral",
                    finding=f"{len(evidence)} evidence record(s) logged; no contradicting warehouse finding yet.",
                )
            )

        # 6. Counterfactual 'maybe true' sensitivity probe
        cf_flipped = False
        if payload is not None:
            cf = self._counterfactual.analyze(payload)
            cf_flipped = any(s.action_changed for s in cf["scenarios"])
            if cf_flipped:
                accept_points.append(
                    "Counterfactual probe flips decision away from 'escalate' under reasonable missing evidence/changes (borderline / maybe true)."
                )
            checks.append(
                EscalationCheckItem(
                    check_name="counterfactual_sensitivity_probe",
                    favors="accept" if cf_flipped else "neutral",
                    finding=(
                        f"Simulated {len(cf['scenarios'])} counterfactual scenario(s); action_flipped={cf_flipped}."
                    ),
                )
            )
        else:
            checks.append(
                EscalationCheckItem(
                    check_name="counterfactual_sensitivity_probe",
                    status="skipped",
                    favors="neutral",
                    finding="Structured ReturnAnalysisPayload unavailable for counterfactual simulation.",
                )
            )

        if stage1_report is not None:
            why_escalated.extend(stage1_report.supporting_signals[:3])
            accept_points.extend(stage1_report.mitigating_signals[:3])

        ctx = {
            "return_id": return_id,
            "stage1_decision": stage1_action,
            "stage1_abuse_probability": abuse_prob,
            "predicted_class": pred_cls,
            "why_escalated": list(dict.fromkeys(why_escalated)),
            "abuse_points": list(dict.fromkeys(abuse_points)),
            "accept_points": list(dict.fromkeys(accept_points)),
            "severe_abuse_signals": severe_abuse_signals,
            "nlp_genuine_max": nlp_genuine_max,
            "product_favors_accept": product_favors_accept,
            "contradicts_claim": contradicts_claim,
            "supports_claim": supports_claim,
            "counterfactual_flipped": cf_flipped,
            "n8n_extra_context": n8n_extra_context or {},
        }
        return checks, ctx

    @staticmethod
    def _deterministic_verdict(
        checks: list[EscalationCheckItem],
        ctx: dict[str, Any],
    ) -> dict[str, Any]:
        abuse_prob = ctx["stage1_abuse_probability"]
        severe = int(ctx["severe_abuse_signals"])
        contradicts = bool(ctx["contradicts_claim"])
        supports = bool(ctx["supports_claim"])
        flipped = bool(ctx["counterfactual_flipped"])
        nlp_genuine = float(ctx["nlp_genuine_max"])
        prod_genuine = bool(ctx["product_favors_accept"])

        # Hard accept protection when claim is verified or plausibly true ('maybe true')
        plausible_genuine = supports or flipped or (nlp_genuine >= 0.50) or prod_genuine

        if contradicts and not supports:
            verdict = Stage2EscalationVerdict.REJECT
            conf = 0.94
            confirmed_abusive = True
            maybe_true = False
            reason = (
                "Rejected by Stage-2 Escalate Automation: physical/custody inspection contradicts claim "
                "alongside Stage-1 escalation signals."
            )
        elif (
            abuse_prob is not None
            and abuse_prob >= 0.85
            and (severe >= 2 or abuse_prob >= 0.95)
            and not plausible_genuine
        ):
            verdict = Stage2EscalationVerdict.REJECT
            conf = round(min(max(abuse_prob, 0.80), 0.98), 4)
            confirmed_abusive = True
            maybe_true = False
            reason = (
                f"Rejected by Stage-2 Escalate Automation: P(abusive)={abuse_prob:.2%} corroborated by "
                f"{severe} risk signal(s) and no mitigating genuine evidence or counterfactual flip."
            )
        else:
            verdict = Stage2EscalationVerdict.ACCEPT
            maybe_true = True
            confirmed_abusive = False
            conf = round(
                0.88 if supports else (0.72 if plausible_genuine else 0.64),
                4,
            )
            reason = (
                "Accepted by Stage-2 Escalate Automation (maybe true / protect genuine customer): "
                "thorough re-check found mitigating genuine signals, product/NLP fit-defect cues, "
                "counterfactual sensitivity, or insufficient multi-signal corroboration to confirm abuse."
            )

        return {
            "verdict": verdict,
            "verdict_confidence": conf,
            "is_maybe_true": maybe_true,
            "is_confirmed_abusive": confirmed_abusive,
            "reasoning_summary": reason,
        }

    def _run_llm_auditor(
        self,
        return_id: str,
        trigger_reason: str,
        checks: list[EscalationCheckItem],
        ctx: dict[str, Any],
        baseline: dict[str, Any],
        n8n_workflow: ParsedN8nWorkflow | None,
    ) -> EscalationAutomationOutput:
        workflow_note = ""
        if n8n_workflow is not None:
            workflow_note = (
                f"\nn8n Workflow: {n8n_workflow.name} | AI nodes: {n8n_workflow.ai_agent_nodes} "
                f"| Prompts: {n8n_workflow.agent_prompts[:2]}"
            )

        system_prompt = (
            "You are ReturnIQ's Stage-2 Escalate Automation AI Agent (second-stage verification triggered "
            "by n8n after Stage-1 routed a return to 'escalate').\n"
            "Your job:\n"
            "1) Inspect WHY the return was sent to 'escalate' (Stage-1 confidence, SHAP drivers, behavioural & text signals).\n"
            "2) Cross-check thoroughly against NLP intent, customer history, SKU defect/size-chart history, evidence chain, "
            "and counterfactual flip sensitivity.\n"
            "3) Decision rule:\n"
            "   - Output verdict='reject' ONLY if abuse is strongly confirmed across multiple corroborating signals "
            "(or contradicting inspection) with no plausible genuine grievance.\n"
            "   - Output verdict='accept' (is_maybe_true=true) whenever the grievance is genuine OR plausibly true ('maybe true': "
            "NLP fit/quality/wrong-item alignment, product defect/size-chart deviation, counterfactual flip, or clean prior flags).\n"
            "Return ONLY valid JSON with keys: verdict ('accept' or 'reject'), verdict_confidence (0..1), "
            "is_maybe_true (bool), is_confirmed_abusive (bool), why_escalated (list[str]), "
            "supporting_abuse_points (list[str]), accept_plausibility_points (list[str]), reasoning_summary (str)."
        )

        prompt_payload = {
            "return_id": return_id,
            "trigger_reason": trigger_reason,
            "stage1_decision": ctx["stage1_decision"],
            "stage1_abuse_probability": ctx["stage1_abuse_probability"],
            "why_escalated": ctx["why_escalated"],
            "thorough_checks": [c.model_dump(mode="json") for c in checks],
            "abuse_points": ctx["abuse_points"],
            "accept_points": ctx["accept_points"],
            "counterfactual_flipped": ctx["counterfactual_flipped"],
            "n8n_extra_context": ctx["n8n_extra_context"],
        }

        turn = self._llm.chat_with_tools(
            messages=[
                {"role": "system", "content": system_prompt + workflow_note},
                {
                    "role": "user",
                    "content": json.dumps(prompt_payload, default=str)[:7000],
                },
            ],
            tools=[],
        )
        raw_content = str(turn.get("content") or "")
        parsed = _safe_parse_llm_json(raw_content)
        active_model = str(turn.get("model_used") or self._settings.llm_model)

        verdict_raw = str(parsed.get("verdict") or baseline["verdict"].value).strip().lower()
        verdict = (
            Stage2EscalationVerdict.REJECT
            if verdict_raw in {"reject", "abusive", "deny"}
            else Stage2EscalationVerdict.ACCEPT
        )
        conf_raw = parsed.get("verdict_confidence")
        try:
            conf = float(conf_raw) if conf_raw is not None else float(baseline["verdict_confidence"])
            conf = round(min(max(conf, 0.0), 1.0), 4)
        except (TypeError, ValueError):
            conf = float(baseline["verdict_confidence"])

        why_escalated = [str(x) for x in (parsed.get("why_escalated") or [])] or ctx["why_escalated"]
        abuse_points = [str(x) for x in (parsed.get("supporting_abuse_points") or [])] or ctx["abuse_points"]
        accept_points = [str(x) for x in (parsed.get("accept_plausibility_points") or [])] or ctx["accept_points"]
        summary = str(parsed.get("reasoning_summary") or "").strip() or (
            raw_content.strip() if raw_content.strip() and not parsed else baseline["reasoning_summary"]
        )

        is_maybe_true = (
            bool(parsed["is_maybe_true"])
            if "is_maybe_true" in parsed
            else (verdict == Stage2EscalationVerdict.ACCEPT)
        )
        is_confirmed_abusive = (
            bool(parsed["is_confirmed_abusive"])
            if "is_confirmed_abusive" in parsed
            else (verdict == Stage2EscalationVerdict.REJECT)
        )

        return EscalationAutomationOutput(
            verdict=verdict,
            verdict_confidence=conf,
            is_maybe_true=is_maybe_true,
            is_confirmed_abusive=is_confirmed_abusive,
            why_escalated=why_escalated,
            thorough_checks=checks,
            supporting_abuse_points=abuse_points,
            accept_plausibility_points=accept_points,
            reasoning_summary=summary,
            counterfactual_flipped=ctx["counterfactual_flipped"],
            agent_execution_mode=AgentExecutionMode.LLM_LIVE,
            llm_provider=self._settings.llm_provider,
            llm_model=active_model,
            raw_findings=ctx,
        )
