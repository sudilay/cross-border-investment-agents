"""Legal Officer node — jurisdiction-aware agentic RAG over 3 legal KBs."""
from __future__ import annotations

import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage

from deal_eval.config import get_llm, settings
from deal_eval.metrics.tracker import llm_invoke
from deal_eval.prompts.legal import LEGAL_ROUTING_PROMPT, LEGAL_SYNTHESIZE_PROMPT, LEGAL_SYSTEM_PROMPT
from deal_eval.retrieval.retriever import format_chunks_for_prompt, retrieve
from deal_eval.state import DealEvaluationState
from deal_eval.utils import parse_json

logger = logging.getLogger(__name__)

# Maps primary jurisdiction ISO codes to applicable legal KBs
_JURISDICTION_KB_MAP: dict[str, list[str]] = {
    "DE": ["kb_law_EU"],
    "EU": ["kb_law_EU"],
    "NL": ["kb_law_EU"],
    "IT": ["kb_law_EU"],
    "ES": ["kb_law_EU"],
    "FR": ["kb_law_EU"],
    "AT": ["kb_law_EU"],
    "CH": ["kb_law_EU"],
    "BE": ["kb_law_EU"],
    "DK": ["kb_law_EU"],
    "PL": ["kb_law_EU"],
    "TR": ["kb_law_TR", "kb_law_EU"],  # TR primary + EU for outbound investor
    "US": ["kb_law_US", "kb_law_EU"],  # US primary + EU for outbound investor
}

ALL_LEGAL_KBS = ["kb_law_EU", "kb_law_TR", "kb_law_US"]


def _select_kbs(jurisdictions: list[str], always_all: bool) -> tuple[list[str], list[str]]:
    """Return (kbs_to_query, kbs_to_skip)."""
    if always_all:
        return ALL_LEGAL_KBS, []

    selected: set[str] = set()
    for jur in jurisdictions:
        jur_upper = jur.upper()
        kbs = _JURISDICTION_KB_MAP.get(jur_upper, ["kb_law_EU"])
        selected.update(kbs)

    skipped = [kb for kb in ALL_LEGAL_KBS if kb not in selected]
    return sorted(selected), skipped


def run(state: DealEvaluationState) -> dict:
    deal_input = state.get("deal_input", {})
    cfg = state.get("_config", {})
    agentic = cfg.get("enable_agentic_kb_routing", True)
    simple_rag = cfg.get("simple_rag", False)
    always_all = cfg.get("legal_always_all_kbs", False)

    jurisdictions = deal_input.get("jurisdictions", [])
    target = deal_input.get("target_company", "")
    deal_type = deal_input.get("deal_type", "")
    thesis = deal_input.get("thesis", "")

    trace: list[dict] = []
    all_docs = []

    llm = get_llm(temperature=settings.temperature_specialist)

    if not agentic or simple_rag or always_all:
        kbs_to_query, kbs_skipped = _select_kbs(jurisdictions, always_all=always_all)
        skip_reasons = [{"kb": kb, "reason": "non-agentic mode — all applicable KBs queried"} for kb in kbs_skipped]
        q = f"{target} {thesis} {' '.join(jurisdictions)} renewable energy legal compliance"
        for kb in kbs_to_query:
            docs = retrieve(kb=kb, query=q, k=settings.retrieval_k)
            all_docs.extend(docs)
            trace.append({
                "step": len(trace) + 1, "kb_queried": kb, "query": q,
                "decision": "query", "reason": "non-agentic mode",
                "retrieved_doc_ids": [d.metadata.get("doc_id", "") for d in docs],
            })
    else:
        # Agentic routing: LLM decides minimum sufficient KB set
        routing_prompt = LEGAL_ROUTING_PROMPT.format(
            deal_input_json=json.dumps(deal_input, ensure_ascii=False, indent=2)
        )
        try:
            routing_raw = llm_invoke(llm, [
                SystemMessage(content=LEGAL_SYSTEM_PROMPT),
                HumanMessage(content=routing_prompt),
            ], "legal_officer_routing")
            routing_decision = parse_json(routing_raw)
            kbs_to_query = [kb for kb in routing_decision.get("kbs_to_query", []) if kb in ALL_LEGAL_KBS]
            if not kbs_to_query:
                kbs_to_query = ["kb_law_EU"]
            kbs_skipped = [kb for kb in ALL_LEGAL_KBS if kb not in kbs_to_query]
            skip_reasons = [
                {"kb": kb, "reason": routing_decision.get("skip_reasons", {}).get(kb, "LLM: not applicable")}
                for kb in kbs_skipped
            ]
        except Exception as exc:
            logger.warning("Legal routing LLM call failed: %s — falling back to jurisdiction map", exc)
            kbs_to_query, kbs_skipped = _select_kbs(jurisdictions, always_all=False)
            skip_reasons = [{"kb": kb, "reason": _skip_reason(kb, jurisdictions)} for kb in kbs_skipped]

        logger.info("Legal officer: query %s, skip %s", kbs_to_query, kbs_skipped)

        step = 1
        for kb in kbs_to_query:
            # Round 1: metadata-filtered by topic tags
            topic_q = f"{' '.join(jurisdictions)} {deal_type} {target} regulatory compliance"
            docs_r1 = retrieve(kb=kb, query=topic_q, k=settings.retrieval_k)
            all_docs.extend(docs_r1)
            trace.append({
                "step": step, "kb_queried": kb, "query": topic_q,
                "decision": "round_1_metadata", "reason": "required round 1 per KB",
                "retrieved_doc_ids": [d.metadata.get("doc_id", "") for d in docs_r1],
            })
            step += 1

            # Round 2: semantic gap-fill
            semantic_q = f"{thesis} legal requirements FDI ESG antitrust {' '.join(jurisdictions)}"
            docs_r2 = retrieve(kb=kb, query=semantic_q, k=3)
            all_docs.extend(docs_r2)
            trace.append({
                "step": step, "kb_queried": kb, "query": semantic_q,
                "decision": "round_2_semantic", "reason": "gap-fill after round 1",
                "retrieved_doc_ids": [d.metadata.get("doc_id", "") for d in docs_r2],
            })
            step += 1

        for sk in kbs_skipped:
            trace.append({
                "step": step, "kb_queried": None, "query": "",
                "decision": "skip", "reason": _skip_reason(sk, jurisdictions),
                "kb_skipped": sk,
            })
            step += 1

    # Synthesis call
    ctx = format_chunks_for_prompt(all_docs, max_chars=5000)
    synth_prompt = LEGAL_SYNTHESIZE_PROMPT.format(
        deal_input_json=json.dumps(deal_input, ensure_ascii=False),
        retrieved_context=ctx,
        trace_json=json.dumps(trace),
    )
    messages = [
        SystemMessage(content=LEGAL_SYSTEM_PROMPT),
        HumanMessage(content=synth_prompt),
    ]
    try:
        raw = llm_invoke(llm, messages, "legal_officer")
        findings = parse_json(raw)
    except Exception as exc:
        logger.error("Legal synthesis failed: %s", exc)
        findings = {
            "legal_score": 50,
            "applicable_jurisdictions": jurisdictions,
            "kbs_queried": kbs_to_query if not simple_rag else ALL_LEGAL_KBS,
            "kbs_skipped_with_reason": skip_reasons if not simple_rag else [],
            "compliance_checks": {k: {"status": "unknown", "note": f"Error: {exc}"}
                                  for k in ("fdi_screening", "sector_licensing", "esg_taxonomy",
                                            "tax_structure", "antitrust", "fx_capital_movement")},
            "red_flags": [f"Legal analysis error: {exc}"],
            "required_clauses": [],
            "citations": [],
            "retrieval_trace": trace,
        }

    findings["retrieval_trace"] = trace
    if "kbs_skipped_with_reason" not in findings:
        findings["kbs_skipped_with_reason"] = skip_reasons

    return {
        "legal_findings": findings,
        "agent_traces": [{
            "actor": "legal_officer",
            "kbs_queried": findings.get("kbs_queried", []),
            "kbs_skipped": kbs_skipped,
            "trace": trace,
            "legal_score": findings.get("legal_score", 50),
        }],
    }


def _skip_reason(kb: str, jurisdictions: list[str]) -> str:
    jur_str = ", ".join(jurisdictions)
    if kb == "kb_law_TR":
        return f"No Turkish jurisdiction in deal ({jur_str}); TR law not applicable"
    elif kb == "kb_law_US":
        return f"No US jurisdiction in deal ({jur_str}); US law not applicable"
    elif kb == "kb_law_EU":
        return f"No EU/European jurisdiction in deal ({jur_str}); EU law not applicable"
    return f"Not applicable for jurisdictions: {jur_str}"
