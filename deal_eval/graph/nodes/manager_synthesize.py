"""Manager Synthesis node — integrates findings, produces verdict, writes memory."""
from __future__ import annotations

import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage

from deal_eval.config import get_llm, settings
from deal_eval.memory.episode_writer import maybe_supersede, write_case, write_record
from deal_eval.metrics.tracker import llm_invoke, tracker
from deal_eval.prompts.manager import MANAGER_SYNTHESIZE_PROMPT, MANAGER_SYSTEM_PROMPT
from deal_eval.state import DealEvaluationState
from deal_eval.utils import parse_json

logger = logging.getLogger(__name__)


def _format_findings(findings: dict | None, label: str) -> str:
    if not findings:
        return f"{label}: Not available (specialist was not invoked or failed)."
    # Strip verbose retrieval_trace for brevity in prompt
    compact = {k: v for k, v in findings.items() if k != "retrieval_trace"}
    return json.dumps(compact, ensure_ascii=False, indent=2)[:2000]


def run(state: DealEvaluationState) -> dict:
    deal_input = state.get("deal_input", {})
    cfg = state.get("_config", {})
    enable_memory = cfg.get("enable_memory", True)
    enable_supersede = cfg.get("enable_supersede", True)
    query_id = state.get("query_id", deal_input.get("query_id", "?"))

    financial_findings = state.get("financial_findings")
    legal_findings = state.get("legal_findings")
    memory_hits_rich = state.get("memory_hits_rich", [])
    memory_hits_records = state.get("memory_hits_records", [])

    # Build memory summaries for prompt
    records_str = "\n\n".join(
        f"[{h['doc_id']}] {h['content'][:300]}" for h in memory_hits_records
    ) or "No past records found."
    cases_str = "\n\n".join(
        f"[{h['doc_id']}] {h['content'][:500]}" for h in memory_hits_rich
    ) or "No case studies found."

    llm = get_llm(temperature=settings.temperature_manager)
    prompt = MANAGER_SYNTHESIZE_PROMPT.format(
        deal_input_json=json.dumps(deal_input, ensure_ascii=False, indent=2),
        memory_records=records_str[:2000],
        memory_cases=cases_str[:2000],
        financial_findings=_format_findings(financial_findings, "Financial Analyst"),
        legal_findings=_format_findings(legal_findings, "Legal Officer"),
    )
    messages = [
        SystemMessage(content=MANAGER_SYSTEM_PROMPT),
        HumanMessage(content=prompt),
    ]

    try:
        raw = llm_invoke(llm, messages, "manager_synthesize")
        verdict_raw = parse_json(raw)
    except Exception as exc:
        logger.error("Manager synthesis LLM call failed: %s", exc)
        verdict_raw = {
            "decision": "INSUFFICIENT_INFO",
            "confidence": 0.1,
            "risk_score": 50,
            "manager_rationale": f"Synthesis error: {exc}",
            "top_risks": ["System error during synthesis"],
            "required_conditions": [],
            "similar_past_deals": [],
            "memory_writes": {"new_record": None, "new_case": None, "superseded_doc_ids": []},
        }

    verdict_raw["query_id"] = query_id

    # Collect citations from specialist findings
    all_citations: list[dict] = []
    for agent_label, findings in [("financial", financial_findings), ("legal", legal_findings)]:
        if findings:
            for cit in findings.get("citations", []):
                all_citations.append({**cit, "agent": agent_label})
    if all_citations:
        verdict_raw.setdefault("citations", all_citations)
    elif "citations" not in verdict_raw:
        verdict_raw["citations"] = []

    # Memory WRITE — only on first synthesis pass (not on guardrail retries)
    retry_count = state.get("retry_count", 0)
    if enable_memory and retry_count == 0:
        try:
            write_record(deal_input, verdict_raw)
            write_case(deal_input, verdict_raw)
            if enable_supersede:
                maybe_supersede(verdict_raw)
        except Exception as exc:
            logger.warning("Memory write failed: %s", exc)

    # Attach metrics snapshot
    metrics_snap = tracker.snapshot()
    verdict_raw["metrics"] = metrics_snap.model_dump()

    return {
        "verdict": verdict_raw,
        "agent_traces": [{
            "step": 99,
            "actor": "manager_synthesize",
            "decision": verdict_raw.get("decision", "?"),
            "reason": verdict_raw.get("manager_rationale", "")[:200],
        }],
        "metrics": verdict_raw["metrics"],
    }
