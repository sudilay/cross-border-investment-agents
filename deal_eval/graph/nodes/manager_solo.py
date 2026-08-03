"""Manager Solo node — single-agent topology (exps 1, 2, 3).

The manager handles everything without dispatching specialists.
"""
from __future__ import annotations

import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage

from deal_eval.config import get_llm, settings
from deal_eval.memory.episode_writer import write_record
from deal_eval.memory.memory_manager import format_memory_for_prompt, read_memory
from deal_eval.metrics.tracker import llm_invoke, tracker
from deal_eval.prompts.manager import MANAGER_SYSTEM_PROMPT
from deal_eval.retrieval.retriever import format_chunks_for_prompt, retrieve, retrieve_all_kbs
from deal_eval.retrieval.kb_registry import ALL_KB_IDS, FINANCIAL_KB_IDS, LEGAL_KB_IDS, MEMORY_KB_IDS
from deal_eval.state import DealEvaluationState
from deal_eval.utils import parse_json

logger = logging.getLogger(__name__)

_SINGLE_AGENT_PROMPT = """\
Deal input (financial_indicators field contains company-specific metrics if provided):
{deal_input_json}

{rag_context}

{memory_context}

Produce the investment committee verdict as the sole evaluator.
Apply all financial and legal reasoning yourself.

CRITICAL: confidence and risk_score MUST always be numeric. Never use null.
Use risk_score=50 and confidence=0.1 for INSUFFICIENT_INFO decisions.

STEP 0 — SCOPE CHECK FIRST: If the deal target is NOT in renewable energy or clean
industrials (solar, wind, hydro, battery, hydrogen, geothermal, EV charging, biomass,
grid software), return INSUFFICIENT_INFO immediately. Bakeries, cruise lines, hotels,
airlines, retail, food & beverage = INSUFFICIENT_INFO, no further analysis.

DECISION GUIDANCE:
- INSUFFICIENT_INFO is ONLY for deals completely outside sector scope. Never use it
  for limited data — use sector benchmarks instead.
- If financial_indicators are provided in deal input, use them DIRECTLY for your
  financial assessment (dscr, leverage_ratio, contracted_revenue_pct, esg_rating, etc.)
  These are primary source data. A dscr=null or contracted_revenue_pct=0 with no revenue
  path is a REJECT signal, not an INSUFFICIENT_INFO.
- If you lack company-specific financials, apply sector benchmark thresholds:
  DSCR >1.10x, leverage <4.0x, contracted revenue preferred, ESG alignment required.
- Financial distress / no revenue mechanism / non-binding offtake only = REJECT.
- Regulatory uncertainty with path to resolution = APPROVE_WITH_CONDITIONS.
- Strong fundamentals + moderate risk = APPROVE_WITH_CONDITIONS or APPROVE.
- Use retrieved context and domain knowledge to make a DECISIVE verdict.

Output valid JSON only:
{{
  "decision": "APPROVE" | "APPROVE_WITH_CONDITIONS" | "REJECT" | "INSUFFICIENT_INFO",
  "confidence": <float 0-1>,
  "risk_score": <int 0-100>,
  "manager_rationale": "<200-400 words>",
  "top_risks": ["<risk>"],
  "required_conditions": ["<condition if AWC>"],
  "similar_past_deals": ["<doc_id>"],
  "citations": [{{"kb": "<kb>", "doc_id": "<doc_id>", "snippet": "<text>", "agent": "manager"}}],
  "memory_writes": {{
    "new_record": {{"sector":"<s>","jurisdiction_target":"<j>","deal_type":"<dt>",
                    "ticket_size_eur_m":<n>,"outcome":"<o>","risk_score":<r>,"tags":[]}},
    "new_case": null,
    "superseded_doc_ids": []
  }}
}}
"""


def run(state: DealEvaluationState) -> dict:
    deal_input = state.get("deal_input", {})
    cfg = state.get("_config", {})
    query_id = state.get("query_id", deal_input.get("query_id", "?"))
    enable_memory = cfg.get("enable_memory", True)
    simple_rag = cfg.get("simple_rag", False)
    agentic = cfg.get("enable_agentic_kb_routing", True)
    inject_condensed = cfg.get("inject_condensed_context", False)

    # Memory read
    hits_rich: list[dict] = []
    hits_records: list[dict] = []
    if enable_memory:
        try:
            hits_rich, hits_records = read_memory(deal_input)
        except Exception:
            pass
    cases_str, records_str = format_memory_for_prompt(hits_rich, hits_records)
    memory_context = f"Past records:\n{records_str}\n\nCase studies:\n{cases_str}" if (hits_rich or hits_records) else ""

    # Condensed context (fair baseline — static KB summary, no vector search)
    condensed_context = ""
    if inject_condensed and not (simple_rag or agentic):
        try:
            from deal_eval.config import BASE_DIR
            ctx_path = BASE_DIR / "data" / "condensed_context.md"
            condensed_context = "Domain knowledge summary:\n" + ctx_path.read_text(encoding="utf-8")
        except Exception:
            pass

    # RAG context — initialized to condensed_context (may be empty string), overridden when RAG is active
    rag_context = condensed_context
    if simple_rag or agentic:
        kb_ids = FINANCIAL_KB_IDS + LEGAL_KB_IDS
        query = f"{deal_input.get('target_company','')} {deal_input.get('thesis','')} renewable energy legal financial"
        docs = retrieve_all_kbs(kb_ids, query, k_per_kb=3)
        if docs:
            prefix = "Domain knowledge summary:\n" + condensed_context + "\n\n" if inject_condensed and condensed_context else ""
            rag_context = prefix + "Retrieved context:\n" + format_chunks_for_prompt(docs, max_chars=4000)

    llm = get_llm(temperature=settings.temperature_manager)
    prompt = _SINGLE_AGENT_PROMPT.format(
        deal_input_json=json.dumps(deal_input, ensure_ascii=False, indent=2),
        rag_context=rag_context,
        memory_context=memory_context,
    )
    messages = [
        SystemMessage(content=MANAGER_SYSTEM_PROMPT),
        HumanMessage(content=prompt),
    ]

    try:
        raw = llm_invoke(llm, messages, "manager_solo")
        verdict_raw = parse_json(raw)
    except Exception as exc:
        logger.error("Manager solo LLM failed: %s", exc)
        verdict_raw = {
            "decision": "INSUFFICIENT_INFO",
            "confidence": 0.1,
            "risk_score": 50,
            "manager_rationale": f"Error: {exc}",
            "top_risks": ["System error"],
            "required_conditions": [],
            "similar_past_deals": [],
            "citations": [],
            "memory_writes": {},
        }

    verdict_raw["query_id"] = query_id

    if enable_memory:
        try:
            write_record(deal_input, verdict_raw)
        except Exception as exc:
            logger.warning("Memory write failed: %s", exc)

    metrics_snap = tracker.snapshot()
    verdict_raw["metrics"] = metrics_snap.model_dump()

    return {
        "verdict": verdict_raw,
        "financial_findings": None,
        "legal_findings": None,
        "memory_hits_rich": hits_rich,
        "memory_hits_records": hits_records,
        "agent_traces": [{
            "step": 10, "actor": "manager_solo",
            "decision": verdict_raw.get("decision", "?"),
            "reason": verdict_raw.get("manager_rationale", "")[:200],
        }],
        "metrics": verdict_raw["metrics"],
    }
