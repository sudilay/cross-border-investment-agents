"""Financial Analyst node — agentic RAG over kb_financials and kb_market_intel."""
from __future__ import annotations

import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage

from deal_eval.config import get_llm, settings
from deal_eval.metrics.tracker import llm_invoke
from deal_eval.prompts.financial import (
    FINANCIAL_CONTINUE_PROMPT,
    FINANCIAL_SYNTHESIZE_PROMPT,
    FINANCIAL_SYSTEM_PROMPT,
)
from deal_eval.retrieval.retriever import format_chunks_for_prompt, retrieve
from deal_eval.state import DealEvaluationState
from deal_eval.utils import parse_json

logger = logging.getLogger(__name__)

MAX_ROUNDS = 4
CHECKS = ["revenue quality and contract durability",
          "leverage and debt structure",
          "liquidity and covenants",
          "profitability and cash generation",
          "audit flags or contingent liabilities"]


def _check_status(findings: dict | None) -> dict:
    if not findings:
        return {c: "unknown" for c in ["a", "b", "c", "d", "e"]}
    return {
        "a": "answered" if findings.get("revenue_quality") else "unknown",
        "b": "answered" if findings.get("leverage_assessment") else "unknown",
        "c": "answered" if findings.get("liquidity_assessment") else "unknown",
        "d": "answered" if findings.get("profitability_assessment") else "unknown",
        "e": "answered" if findings.get("red_flags") is not None else "unknown",
    }


def run(state: DealEvaluationState) -> dict:
    deal_input = state.get("deal_input", {})
    cfg = state.get("_config", {})
    agentic = cfg.get("enable_agentic_kb_routing", True)
    simple_rag = cfg.get("simple_rag", False)

    target = deal_input.get("target_company", "")
    trace: list[dict] = []
    all_docs = []
    rounds = 0

    llm = get_llm(temperature=settings.temperature_specialist)

    if simple_rag:
        # Non-agentic: query both KBs with one merged call
        q = f"financial profile {target} renewable energy"
        for kb in ["kb_financials", "kb_market_intel"]:
            docs = retrieve(kb=kb, query=q, k=settings.retrieval_k)
            all_docs.extend(docs)
            trace.append({"step": rounds + 1, "kb_queried": kb, "query": q,
                          "decision": "query_all", "reason": "simple_rag mode",
                          "retrieved_doc_ids": [d.metadata.get("doc_id", "") for d in docs]})
            rounds += 1
    else:
        # Round 1: always kb_financials filtered by target_company
        meta_filter = {"target_company": target} if target else None
        docs = retrieve(
            kb="kb_financials",
            query=f"financial profile of {target}",
            metadata_filter=meta_filter,
            k=settings.retrieval_k,
        )
        # Fallback without filter if nothing found
        if not docs:
            docs = retrieve(kb="kb_financials", query=f"financial profile {target} renewable energy", k=settings.retrieval_k)
        all_docs.extend(docs)
        trace.append({
            "step": 1, "kb_queried": "kb_financials",
            "query": f"financial profile of {target}",
            "filter": meta_filter or {},
            "decision": "continue",
            "reason": "Round 1 always queries kb_financials",
            "retrieved_doc_ids": [d.metadata.get("doc_id", "") for d in docs],
        })
        rounds = 1

        # Agentic ReAct loop
        if agentic:
            interim_findings: dict = {}
            while rounds < MAX_ROUNDS:
                ctx = format_chunks_for_prompt(all_docs)
                checks = _check_status(interim_findings)
                prompt = FINANCIAL_CONTINUE_PROMPT.format(
                    deal_input_json=json.dumps(deal_input, ensure_ascii=False),
                    retrieved_context=ctx[:3000],
                    trace_json=json.dumps(trace[-3:]),
                    check_a=checks["a"], check_b=checks["b"],
                    check_c=checks["c"], check_d=checks["d"], check_e=checks["e"],
                    rounds_used=rounds,
                )
                messages = [
                    SystemMessage(content=FINANCIAL_SYSTEM_PROMPT),
                    HumanMessage(content=prompt),
                ]
                try:
                    raw = llm_invoke(llm, messages, "financial_analyst")
                    decision = parse_json(raw)
                except Exception as exc:
                    logger.warning("Financial continue call failed: %s", exc)
                    break

                action = decision.get("action", "stop")
                reason = decision.get("reason", "")

                trace.append({
                    "step": rounds + 1,
                    "kb_queried": decision.get("kb", ""),
                    "query": decision.get("query", ""),
                    "decision": action,
                    "reason": reason,
                    "retrieved_doc_ids": [],
                })

                if action == "stop":
                    break

                # Fetch next batch
                next_kb = decision.get("kb", "kb_financials")
                next_q = decision.get("query", f"{target} sector benchmarks")
                next_filter = decision.get("filter") or None
                if next_filter == {}:
                    next_filter = None
                new_docs = retrieve(kb=next_kb, query=next_q, metadata_filter=next_filter, k=settings.retrieval_k)
                all_docs.extend(new_docs)
                trace[-1]["retrieved_doc_ids"] = [d.metadata.get("doc_id", "") for d in new_docs]
                rounds += 1

    # Final synthesis call
    ctx = format_chunks_for_prompt(all_docs, max_chars=5000)
    synth_prompt = FINANCIAL_SYNTHESIZE_PROMPT.format(
        deal_input_json=json.dumps(deal_input, ensure_ascii=False),
        retrieved_context=ctx,
        trace_json=json.dumps(trace),
    )
    messages = [
        SystemMessage(content=FINANCIAL_SYSTEM_PROMPT),
        HumanMessage(content=synth_prompt),
    ]
    try:
        raw = llm_invoke(llm, messages, "financial_analyst")
        findings = parse_json(raw)
    except Exception as exc:
        logger.error("Financial synthesis failed: %s", exc)
        findings = {
            "financial_score": 50,
            "revenue_quality": "Unable to assess — LLM error",
            "leverage_assessment": "Unable to assess",
            "liquidity_assessment": "Unable to assess",
            "profitability_assessment": "Unable to assess",
            "red_flags": [f"Financial analysis error: {exc}"],
            "green_flags": [],
            "citations": [],
            "retrieval_trace": trace,
            "insufficient_data": True,
        }

    findings["retrieval_trace"] = trace

    return {
        "financial_findings": findings,
        "agent_traces": [{
            "actor": "financial_analyst",
            "rounds": rounds,
            "trace": trace,
            "financial_score": findings.get("financial_score", 50),
        }],
    }
