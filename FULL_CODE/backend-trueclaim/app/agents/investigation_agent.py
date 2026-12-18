"""Module A: Automated Return Investigation Agent using external LLM tool-calling."""

from dataclasses import dataclass
import json
import re
from typing import TYPE_CHECKING, Any, Callable

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.db.models import AgentExecutionMode
from app.ml.adaptive_evidence import AdaptiveEvidenceEngine
from app.ml.counterfactual import CounterfactualAnalyzer
from app.ml.product_insights import ProductInsightsAnalyzer
from app.schemas.prediction import PredictionAnalyzeResponse
from app.schemas.return_data import ReturnAnalysisPayload

if TYPE_CHECKING:
    from app.services.persistence import PredictionAndIntegrationRepository


logger = get_logger(__name__)


@dataclass(frozen=True)
class AgentInvestigationOutput:
    """Structured result from running the ReturnInvestigationAgent."""

    agent_execution_mode: AgentExecutionMode
    llm_provider: str | None
    llm_model: str | None
    executive_summary: str
    risk_assessment: str
    supporting_signals: list[str]
    mitigating_signals: list[str]
    evidence_gaps: list[str]
    recommended_next_steps: list[str]
    escalation_recommended: bool
    human_review_required: bool
    tool_trace: list[dict[str, Any]]
    raw_findings: dict[str, Any]


class ExternalLLMClient:
    """HTTP client for external LLM tool-calling APIs (OpenAI-compatible / Anthropic / Gemini)."""

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._http_client = http_client

    @property
    def is_configured(self) -> bool:
        return bool(self._settings.resolved_llm_api_key)

    def _candidate_models(self, model_override: str | None = None) -> list[str]:
        candidates = list(self._settings.available_llm_models)
        if model_override and model_override.strip():
            override = model_override.strip()
            return [override, *[m for m in candidates if m != override]]
        return candidates

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model_override: str | None = None,
    ) -> dict[str, Any]:
        """Execute one chat completion turn with OpenAI-compatible/Groq tool definitions."""
        if not self.is_configured:
            raise RuntimeError("RETURNIQ_LLM_API_KEY / GROQ_API_KEY is not configured.")

        provider = self._settings.llm_provider.lower().strip()
        if provider in ("openai", "openai_compatible", "groq"):
            return self._call_openai_compatible(messages, tools, model_override=model_override)
        if provider == "anthropic":
            return self._call_anthropic(messages, tools)
        if provider == "gemini":
            return self._call_gemini(messages, tools)
        raise ValueError(f"Unsupported RETURNIQ_LLM_PROVIDER '{self._settings.llm_provider}'.")

    def _post_json(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        if self._http_client is not None:
            resp = self._http_client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return dict(resp.json())
        with httpx.Client(timeout=self._settings.llm_timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return dict(resp.json())

    def _call_openai_compatible(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model_override: str | None = None,
    ) -> dict[str, Any]:
        base = self._settings.resolved_llm_base_url
        api_key = self._settings.resolved_llm_api_key
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        candidates = self._candidate_models(model_override)
        data: dict[str, Any] | None = None
        model_used = candidates[0]

        for idx, candidate_model in enumerate(candidates):
            body: dict[str, Any] = {
                "model": candidate_model,
                "temperature": self._settings.llm_temperature,
                "messages": messages,
            }
            if tools:
                body["tools"] = tools
                body["tool_choice"] = "auto"

            try:
                data = self._post_json(
                    f"{base}/chat/completions",
                    headers=headers,
                    payload=body,
                )
                model_used = str(data.get("model") or candidate_model)
                break
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                detail_low = (exc.response.text or "").lower()
                retryable_model_err = status in {404, 429, 500, 502, 503, 504} or (
                    status == 400 and ("model" in detail_low or "tool" in detail_low)
                )
                if retryable_model_err and idx + 1 < len(candidates):
                    logger.warning(
                        "LLM call failed on model '%s' (HTTP %s); failing over to '%s'",
                        candidate_model,
                        status,
                        candidates[idx + 1],
                    )
                    continue
                raise

        assert data is not None
        msg = data["choices"][0]["message"]
        return {
            "content": msg.get("content") or "",
            "tool_calls": [
                {
                    "id": tc["id"],
                    "name": tc["function"]["name"],
                    "arguments": json.loads(tc["function"].get("arguments") or "{}") or {},
                }
                for tc in (msg.get("tool_calls") or [])
            ],
            "raw_assistant_message": msg,
            "model_used": model_used,
        }

    def _call_anthropic(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        base = (self._settings.llm_base_url or "https://api.anthropic.com/v1").rstrip("/")
        system_prompt = "\n".join(m["content"] for m in messages if m["role"] == "system")
        conv = [m for m in messages if m["role"] != "system"]
        anthropic_tools = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "input_schema": t["function"]["parameters"],
            }
            for t in tools
        ]
        data = self._post_json(
            f"{base}/messages",
            headers={
                "x-api-key": str(self._settings.llm_api_key),
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            payload={
                "model": self._settings.llm_model,
                "max_tokens": 1200,
                "system": system_prompt,
                "messages": conv,
                "tools": anthropic_tools,
            },
        )
        text_parts = [b["text"] for b in data.get("content", []) if b.get("type") == "text"]
        tool_calls = [
            {"id": b["id"], "name": b["name"], "arguments": b.get("input", {})}
            for b in data.get("content", [])
            if b.get("type") == "tool_use"
        ]
        return {"content": "\n".join(text_parts), "tool_calls": tool_calls, "raw_assistant_message": data}

    def _call_gemini(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        base = (
            self._settings.llm_base_url
            or "https://generativelanguage.googleapis.com/v1beta"
        ).rstrip("/")
        url = f"{base}/models/{self._settings.llm_model}:generateContent?key={self._settings.llm_api_key}"
        prompt_text = "\n".join(f"{m['role'].upper()}: {m.get('content', '')}" for m in messages)
        fn_decls = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "parameters": t["function"]["parameters"],
            }
            for t in tools
        ]
        data = self._post_json(
            url,
            headers={"Content-Type": "application/json"},
            payload={
                "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
                "tools": [{"functionDeclarations": fn_decls}],
            },
        )
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text_parts = [p["text"] for p in parts if "text" in p]
        tool_calls = [
            {
                "id": f"gem_{idx}",
                "name": p["functionCall"]["name"],
                "arguments": p["functionCall"].get("args", {}),
            }
            for idx, p in enumerate(parts)
            if "functionCall" in p
        ]
        return {"content": "\n".join(text_parts), "tool_calls": tool_calls, "raw_assistant_message": data}


class ReturnInvestigationAgent:
    """Tool-calling investigation agent retrieving ReturnIQ context and emitting structured reports."""

    def __init__(
        self,
        settings: Settings,
        repository: "PredictionAndIntegrationRepository",
        product_analyzer: ProductInsightsAnalyzer,
        adaptive_evidence: AdaptiveEvidenceEngine,
        counterfactual_analyzer: CounterfactualAnalyzer,
        llm_client: ExternalLLMClient | None = None,
    ) -> None:
        self._settings = settings
        self._repository = repository
        self._product_analyzer = product_analyzer
        self._adaptive_evidence = adaptive_evidence
        self._counterfactual = counterfactual_analyzer
        self._llm = llm_client or ExternalLLMClient(settings)

    def investigate(
        self,
        organization_id: str,
        return_id: str,
        trigger_reason: str,
        prediction: PredictionAnalyzeResponse | None,
        payload: ReturnAnalysisPayload | None,
        include_counterfactual_probe: bool = True,
    ) -> AgentInvestigationOutput:
        tools_map, tool_schemas = self._build_tools(
            organization_id=organization_id,
            return_id=return_id,
            prediction=prediction,
            payload=payload,
        )

        # Case 1: External LLM API is configured -> run real multi-step tool-calling agent loop
        if self._llm.is_configured:
            return self._run_live_llm_loop(
                trigger_reason=trigger_reason,
                return_id=return_id,
                tools_map=tools_map,
                tool_schemas=tool_schemas,
                prediction=prediction,
                payload=payload,
            )

        # Case 2: No LLM API key -> run deterministic tool retrieval cleanly
        trace: list[dict[str, Any]] = []
        collected: dict[str, Any] = {}
        tool_sequence = [
            "get_return_and_prediction_context",
            "get_product_insights_summary",
            "get_evidence_chain",
            "get_adaptive_evidence_recommendations",
        ]
        if include_counterfactual_probe and payload is not None:
            tool_sequence.append("run_counterfactual_probe")

        for step, tool_name in enumerate(tool_sequence, start=1):
            result = tools_map[tool_name]({})
            collected[tool_name] = result
            trace.append(
                {
                    "step": step,
                    "tool_name": tool_name,
                    "arguments": {},
                    "summary": result.get("summary", f"Executed {tool_name}."),
                }
            )

        if self._settings.is_mock_mode:
            return self._synthesize_mock_report(
                return_id=return_id,
                trigger_reason=trigger_reason,
                prediction=prediction,
                collected=collected,
                trace=trace,
            )

        return self._unconfigured_llm_report(
            return_id=return_id,
            trigger_reason=trigger_reason,
            prediction=prediction,
            collected=collected,
            trace=trace,
        )

    def _build_tools(
        self,
        organization_id: str,
        return_id: str,
        prediction: PredictionAnalyzeResponse | None,
        payload: ReturnAnalysisPayload | None,
    ) -> tuple[dict[str, Callable[[dict[str, Any]], dict[str, Any]]], list[dict[str, Any]]]:
        def _get_context(_: dict[str, Any]) -> dict[str, Any]:
            ctx: dict[str, Any] = {"return_id": return_id}
            if payload is not None:
                ctx["return_request"] = payload.return_request.model_dump(mode="json")
                ctx["customer"] = payload.customer.model_dump(mode="json")
                ctx["order"] = payload.order.model_dump(mode="json")
                ctx["order_item"] = payload.order_item.model_dump(mode="json")
                ctx["product"] = payload.product.model_dump(mode="json")
            if prediction is not None:
                ctx["prediction"] = {
                    "prediction_id": prediction.prediction_id,
                    "prediction_status": prediction.prediction_status.value,
                    "predicted_class": prediction.predicted_class.value if prediction.predicted_class else None,
                    "class_probabilities": prediction.class_probabilities.as_dict() if prediction.class_probabilities else None,
                    "confidence": prediction.confidence,
                    "recommended_action": prediction.recommended_action.value if prediction.recommended_action else None,
                    "expected_cost": prediction.expected_cost,
                    "risk_indicators": [r.model_dump(mode="json") for r in prediction.risk_indicators],
                    "nlp_findings": prediction.nlp_findings.model_dump(mode="json"),
                    "shap_top_features": [
                        f.model_dump(mode="json") for f in prediction.shap_explanations.top_features[:5]
                    ],
                }
            ctx["summary"] = f"Retrieved context for return '{return_id}'."
            return ctx

        def _get_product_insights(_: dict[str, Any]) -> dict[str, Any]:
            product_id = payload.product.product_id if payload else None
            if not product_id:
                return {"summary": "No product_id available in context.", "insights": None}
            rows = self._repository.list_predictions_for_product(product_id)
            ins = self._product_analyzer.analyze_product_history(product_id, rows)
            return {
                "summary": f"Product insights status={ins.insight_status}, total={ins.total_analyzed_returns}.",
                "insights": ins.model_dump(mode="json"),
            }

        def _get_evidence(_: dict[str, Any]) -> dict[str, Any]:
            records = self._repository.list_evidence_for_return(return_id, organization_id)
            reqs = self._repository.list_evidence_requests_for_return(return_id, organization_id)
            return {
                "summary": f"Found {len(records)} evidence record(s) and {len(reqs)} evidence request(s).",
                "evidence_records": [r.model_dump(mode="json") for r in records],
                "evidence_requests": [q.model_dump(mode="json") for q in reqs],
            }

        def _get_adaptive_evidence(_: dict[str, Any]) -> dict[str, Any]:
            existing = self._repository.list_evidence_for_return(return_id, organization_id)
            recs, summary = self._adaptive_evidence.recommend(
                return_id=return_id,
                payload=payload,
                prediction=prediction,
                existing_evidence=existing,
            )
            return {
                "summary": summary,
                "recommendations": [r.model_dump(mode="json") for r in recs],
            }

        def _run_cf(_: dict[str, Any]) -> dict[str, Any]:
            if payload is None:
                return {"summary": "Base payload unavailable for counterfactual simulation.", "result": None}
            cf = self._counterfactual.analyze(payload)
            return {
                "summary": f"Simulated {len(cf['scenarios'])} counterfactual scenario(s) (hypothetical).",
                "counterfactual_status": cf["counterfactual_status"].value,
                "influential_factors": cf["influential_factors"],
                "scenarios": [s.model_dump(mode="json") for s in cf["scenarios"]],
            }

        handlers = {
            "get_return_and_prediction_context": _get_context,
            "get_product_insights_summary": _get_product_insights,
            "get_evidence_chain": _get_evidence,
            "get_adaptive_evidence_recommendations": _get_adaptive_evidence,
            "run_counterfactual_probe": _run_cf,
        }
        schemas = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": desc,
                    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
                },
            }
            for name, desc in (
                ("get_return_and_prediction_context", "Retrieve order, customer, product, return, ML probabilities, NLP findings, and SHAP attributions."),
                ("get_product_insights_summary", "Retrieve aggregated product-level return defect and fit insights."),
                ("get_evidence_chain", "Retrieve timestamped evidence records and inspection history for the return."),
                ("get_adaptive_evidence_recommendations", "Identify missing evidence requirements based on reason and risk signals."),
                ("run_counterfactual_probe", "Simulate hypothetical counterfactual changes to evaluate factor sensitivity."),
            )
        ]
        return handlers, schemas

    def _run_live_llm_loop(
        self,
        trigger_reason: str,
        return_id: str,
        tools_map: dict[str, Callable[[dict[str, Any]], dict[str, Any]]],
        tool_schemas: list[dict[str, Any]],
        prediction: PredictionAnalyzeResponse | None = None,
        payload: ReturnAnalysisPayload | None = None,
    ) -> AgentInvestigationOutput:
        system_prompt = (
            "You are ReturnIQ's Return Investigation Agent. Gather return, customer, product, "
            "evidence, and counterfactual context using tools (you may call multiple tools in parallel "
            "to minimize round-trips). Never recommend automatic customer rejection; predictions are "
            "risk indicators requiring human review when uncertain. "
            "Your final response MUST be a single JSON object (no markdown fences) with keys: "
            "executive_summary (concise 2-sentence overview with P(abusive) and recommended action), "
            "risk_assessment (why this decision level was assigned), "
            "supporting_signals (list of 4-6 detailed bullet points citing exact numbers: calibrated probabilities, "
            "top SHAP feature attributions and direction, delivery-to-return timing, item/order value, customer prior history, NLP text signals), "
            "mitigating_signals (list of concrete counter-signals or benign factors), "
            "evidence_gaps (list of missing physical/warehouse/photo verification items), "
            "recommended_next_steps (list of concrete human-review actions), "
            "escalation_recommended (bool), human_review_required (bool)."
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": f"Investigate return_id='{return_id}'. Trigger reason: {trigger_reason}",
            },
        ]
        trace: list[dict[str, Any]] = []
        raw_collected: dict[str, Any] = {}
        final_content = ""
        active_model = self._settings.llm_model

        for _iteration in range(1, self._settings.llm_max_iterations + 1):
            override = active_model if active_model != self._settings.llm_model else None
            turn = self._llm.chat_with_tools(messages, tool_schemas, model_override=override)
            if turn.get("model_used"):
                active_model = str(turn["model_used"])
            tool_calls = turn.get("tool_calls") or []
            if not tool_calls:
                final_content = turn.get("content") or ""
                break

            messages.append(_sanitize_assistant_message(turn.get("raw_assistant_message"), turn.get("content") or ""))
            for tc in tool_calls:
                t_name = tc["name"]
                t_args = tc.get("arguments") or {}
                handler = tools_map.get(t_name)
                t_result = (
                    handler(t_args)
                    if handler
                    else {"error": f"Unknown tool '{t_name}'"}
                )
                raw_collected[t_name] = t_result
                trace.append(
                    {
                        "step": len(trace) + 1,
                        "tool_name": t_name,
                        "arguments": t_args,
                        "summary": str(t_result.get("summary", f"Executed {t_name}")),
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": t_name,
                        "content": json.dumps(t_result, default=str)[:4000],
                    }
                )

        if not final_content.strip():
            try:
                override = active_model if active_model != self._settings.llm_model else None
                synthesis_turn = self._llm.chat_with_tools(
                    messages
                    + [
                        {
                            "role": "user",
                            "content": (
                                "Stop calling tools. Return ONLY the valid JSON investigation object now with detailed "
                                "point-by-point supporting_signals explaining why this case is escalated/flagged or approved."
                            ),
                        }
                    ],
                    tools=[],
                    model_override=override,
                )
                if synthesis_turn.get("model_used"):
                    active_model = str(synthesis_turn["model_used"])
                final_content = str(synthesis_turn.get("content") or "")
            except Exception as exc:
                logger.warning("Final LLM synthesis turn failed for '%s': %s", return_id, exc)

        parsed = _safe_parse_llm_json(final_content)
        backup = _build_grounded_fallback_report(
            return_id=return_id,
            trigger_reason=trigger_reason,
            prediction=prediction,
            payload=payload,
            collected=raw_collected,
        )

        exec_summary = str(parsed.get("executive_summary") or "").strip()
        if not exec_summary:
            exec_summary = final_content.strip() if final_content.strip() and not parsed else backup["executive_summary"]

        risk_assessment = str(parsed.get("risk_assessment") or "").strip() or backup["risk_assessment"]
        supporting_signals = [str(x) for x in (parsed.get("supporting_signals") or [])]
        if not supporting_signals and prediction is not None:
            supporting_signals = backup["supporting_signals"]

        mitigating_signals = [str(x) for x in (parsed.get("mitigating_signals") or [])]
        if not mitigating_signals and not parsed and prediction is not None:
            mitigating_signals = backup["mitigating_signals"]

        evidence_gaps = [str(x) for x in (parsed.get("evidence_gaps") or [])]
        if not evidence_gaps and prediction is not None:
            evidence_gaps = backup["evidence_gaps"]

        recommended_next_steps = [str(x) for x in (parsed.get("recommended_next_steps") or [])]
        if not recommended_next_steps and prediction is not None:
            recommended_next_steps = backup["recommended_next_steps"]

        escalation_recommended = (
            bool(parsed["escalation_recommended"])
            if "escalation_recommended" in parsed
            else backup["escalation_recommended"]
        )
        human_review_required = (
            bool(parsed["human_review_required"])
            if "human_review_required" in parsed
            else backup["human_review_required"]
        )

        return AgentInvestigationOutput(
            agent_execution_mode=AgentExecutionMode.LLM_LIVE,
            llm_provider=self._settings.llm_provider,
            llm_model=active_model,
            executive_summary=exec_summary,
            risk_assessment=risk_assessment,
            supporting_signals=supporting_signals,
            mitigating_signals=mitigating_signals,
            evidence_gaps=evidence_gaps,
            recommended_next_steps=recommended_next_steps,
            escalation_recommended=escalation_recommended,
            human_review_required=human_review_required,
            tool_trace=trace,
            raw_findings=raw_collected,
        )

    def _synthesize_mock_report(
        self,
        return_id: str,
        trigger_reason: str,
        prediction: PredictionAnalyzeResponse | None,
        collected: dict[str, Any],
        trace: list[dict[str, Any]],
    ) -> AgentInvestigationOutput:
        supporting: list[str] = []
        mitigating: list[str] = []
        gaps: list[str] = []
        next_steps: list[str] = []

        if prediction is not None:
            for ind in prediction.risk_indicators:
                supporting.append(f"[{ind.severity}] {ind.code}: {ind.description}")
            if prediction.nlp_findings.has_meaningful_text:
                mitigating.append(
                    f"Customer provided return text ({prediction.nlp_findings.word_count} words, "
                    f"theme={prediction.nlp_findings.inferred_reason_theme})."
                )
            if prediction.class_probabilities and prediction.class_probabilities.abusive < 0.30:
                mitigating.append(
                    f"Low mock abuse probability ({prediction.class_probabilities.abusive:.1%})."
                )

        adaptive = collected.get("get_adaptive_evidence_recommendations", {})
        for rec in adaptive.get("recommendations", []):
            if not rec.get("already_collected"):
                gaps.append(f"Missing {rec['evidence_type']}: {rec['rationale']}")
                next_steps.append(rec["instructions"])

        escalation = bool(
            prediction
            and prediction.recommended_action
            and prediction.recommended_action.value == "escalate"
        )
        if not next_steps:
            next_steps.append("Route to human reviewer for final resolution.")

        return AgentInvestigationOutput(
            agent_execution_mode=AgentExecutionMode.MOCK_DEVELOPMENT,
            llm_provider="mock_development",
            llm_model="deterministic-mock-agent",
            executive_summary=(
                f"MOCK DEVELOPMENT MODE: Retrieved context for return '{return_id}' "
                f"(trigger: {trigger_reason}). Found {len(supporting)} risk signal(s) and "
                f"{len(gaps)} evidence gap(s)."
            ),
            risk_assessment=(
                f"Predicted class={prediction.predicted_class.value if prediction and prediction.predicted_class else 'unknown'}, "
                f"recommended_action={prediction.recommended_action.value if prediction and prediction.recommended_action else 'inspect'}."
            ),
            supporting_signals=supporting,
            mitigating_signals=mitigating,
            evidence_gaps=gaps,
            recommended_next_steps=next_steps,
            escalation_recommended=escalation,
            human_review_required=True,
            tool_trace=trace,
            raw_findings=collected,
        )

    def _unconfigured_llm_report(
        self,
        return_id: str,
        trigger_reason: str,
        prediction: PredictionAnalyzeResponse | None,
        collected: dict[str, Any],
        trace: list[dict[str, Any]],
    ) -> AgentInvestigationOutput:
        adaptive = collected.get("get_adaptive_evidence_recommendations", {})
        gaps = [
            f"Missing {rec['evidence_type']}: {rec['rationale']}"
            for rec in adaptive.get("recommendations", [])
            if not rec.get("already_collected")
        ]
        return AgentInvestigationOutput(
            agent_execution_mode=AgentExecutionMode.LLM_NOT_CONFIGURED,
            llm_provider=self._settings.llm_provider,
            llm_model=self._settings.llm_model,
            executive_summary=(
                f"External LLM API key for '{self._settings.llm_provider}' ({self._settings.llm_model}) is not configured "
                f"(set RETURNIQ_GROQ_API_KEY / GROQ_API_KEY or RETURNIQ_LLM_API_KEY). "
                f"Deterministic context retrieval completed for return '{return_id}' "
                f"(trigger: {trigger_reason}); human investigation required."
            ),
            risk_assessment=(
                "LLM synthesis unavailable; refer to structured ML/NLP signals and evidence chain."
            ),
            supporting_signals=[
                f"[{ind.severity}] {ind.code}: {ind.description}"
                for ind in (prediction.risk_indicators if prediction else [])
            ],
            mitigating_signals=[],
            evidence_gaps=gaps,
            recommended_next_steps=[
                "Configure RETURNIQ_LLM_API_KEY to enable automated LLM synthesis, or assign to human reviewer."
            ],
            escalation_recommended=bool(
                prediction
                and prediction.recommended_action
                and prediction.recommended_action.value == "escalate"
            ),
            human_review_required=True,
            tool_trace=trace,
            raw_findings=collected,
        )


def _sanitize_assistant_message(
    raw_msg: dict[str, Any] | None, fallback_content: str
) -> dict[str, Any]:
    """Keep only standard OpenAI chat fields when replaying assistant tool turns across providers."""
    if not raw_msg:
        return {"role": "assistant", "content": fallback_content}
    cleaned: dict[str, Any] = {
        "role": raw_msg.get("role") or "assistant",
        "content": raw_msg.get("content") or "",
    }
    if raw_msg.get("tool_calls"):
        cleaned["tool_calls"] = raw_msg["tool_calls"]
    return cleaned


def _build_grounded_fallback_report(
    return_id: str,
    trigger_reason: str,
    prediction: PredictionAnalyzeResponse | None,
    payload: ReturnAnalysisPayload | None,
    collected: dict[str, Any],
) -> dict[str, Any]:
    """Construct concrete point-by-point grounded findings from ML/SHAP/evidence outputs."""
    supporting: list[str] = []
    mitigating: list[str] = []
    gaps: list[str] = []
    next_steps: list[str] = []

    action = (
        prediction.recommended_action.value
        if prediction and prediction.recommended_action
        else "inspect"
    )
    abuse_prob = (
        prediction.class_probabilities.abusive
        if prediction and prediction.class_probabilities
        else None
    )

    if prediction is not None:
        if abuse_prob is not None:
            supporting.append(
                f"Calibrated abuse probability is {abuse_prob:.2%} "
                f"(predicted class: {prediction.predicted_class.value if prediction.predicted_class else 'unknown'}, "
                f"cost-optimal action: {action})."
            )
        for ind in prediction.risk_indicators:
            supporting.append(f"[{ind.severity}] {ind.code}: {ind.description}")
        pos_shap = [
            f for f in prediction.shap_explanations.top_features if f.shap_value > 0
        ][:4]
        for feat in pos_shap:
            supporting.append(
                f"SHAP driver {feat.feature}={feat.value} increased P(abusive) by +{feat.shap_value:.3f}."
            )
        neg_shap = [
            f for f in prediction.shap_explanations.top_features if f.shap_value < 0
        ][:2]
        for feat in neg_shap:
            mitigating.append(
                f"SHAP mitigating factor {feat.feature}={feat.value} reduced P(abusive) by {feat.shap_value:.3f}."
            )
        if prediction.nlp_findings.has_meaningful_text and abuse_prob is not None and abuse_prob < 0.45:
            mitigating.append(
                f"Customer provided descriptive complaint text ({prediction.nlp_findings.word_count} words, "
                f"theme={prediction.nlp_findings.inferred_reason_theme})."
            )

    if payload is not None:
        supporting.append(
            f"Order/item context: price ₹{payload.order_item.unit_price:.0f}, "
            f"prior returns={payload.customer.total_returns_count}/{payload.customer.total_orders_count}, "
            f"refund method={payload.return_request.refund_method}."
        )

    adaptive = collected.get("get_adaptive_evidence_recommendations", {})
    for rec in adaptive.get("recommendations", []):
        if not rec.get("already_collected"):
            gaps.append(f"Missing {rec['evidence_type']}: {rec['rationale']}")
            next_steps.append(rec["instructions"])

    cf = collected.get("run_counterfactual_probe", {})
    if cf.get("influential_factors"):
        mitigating.append(
            f"Counterfactual sensitivity indicates decision shifts with: {', '.join(str(x) for x in cf['influential_factors'][:3])}."
        )

    if not next_steps:
        next_steps.append(
            "Verify physical parcel condition and SKU barcode/weight log upon warehouse receipt before refund settlement."
            if action in {"escalate", "inspect"}
            else "Proceed with standard human/policy verification."
        )

    prob_str = f" with calibrated P(abusive)={abuse_prob:.2%}" if abuse_prob is not None else ""
    return {
        "executive_summary": (
            f"Return '{return_id}' is routed to '{action}'{prob_str} "
            f"(trigger: {trigger_reason}). Review the point-by-point SHAP, behavioural, and NLP risk drivers below."
        ),
        "risk_assessment": (
            f"Assigned '{action}' risk tier based on calibrated multiclass probabilities, "
            f"10:1 cost-sensitive threshold, and {len(supporting)} supporting signal(s)."
        ),
        "supporting_signals": supporting,
        "mitigating_signals": mitigating,
        "evidence_gaps": gaps,
        "recommended_next_steps": next_steps,
        "escalation_recommended": action == "escalate",
        "human_review_required": True,
    }


def _safe_parse_llm_json(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
        return {}
