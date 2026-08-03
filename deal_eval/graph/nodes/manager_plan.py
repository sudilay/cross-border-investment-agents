"""Manager Plan node — decides which specialists to invoke + memory lookup."""
from __future__ import annotations

import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage

from deal_eval.config import get_llm, settings
from deal_eval.memory.memory_manager import format_memory_for_prompt, read_memory
from deal_eval.metrics.tracker import llm_invoke
from deal_eval.prompts.manager import MANAGER_PLAN_PROMPT, MANAGER_SYSTEM_PROMPT
from deal_eval.state import DealEvaluationState
from deal_eval.utils import parse_json

logger = logging.getLogger(__name__)


def run(state: DealEvaluationState) -> dict:
    deal_input = state.get("deal_input", {})
    cfg = state.get("_config", {})
    enable_memory = cfg.get("enable_memory", True)
    topology = cfg.get("topology", "hub_spoke")

    # Memory read (skip if disabled)
    hits_rich: list[dict] = []
    hits_records: list[dict] = []
    if enable_memory:
        try:
            hits_rich, hits_records = read_memory(deal_input)
        except Exception as exc:
            logger.warning("Memory read failed: %s", exc)

    cases_str, records_str = format_memory_for_prompt(hits_rich, hits_records)
    memory_context = f"Past records:\n{records_str}\n\nCase studies:\n{cases_str}"

    # For swarm topology, always dispatch both specialists
    if topology == "swarm":
        plan = {
            "specialists_needed": ["financial", "legal"],
            "rationale": "Swarm topology: all specialists always run.",
            "memory_lookup_query_structured": "",
            "memory_lookup_query_semantic": "",
        }
        return {
            "manager_plan": plan,
            "memory_hits_rich": hits_rich,
            "memory_hits_records": hits_records,
            "agent_traces": [{
                "step": 2, "actor": "manager_plan",
                "decision": "dispatch_both",
                "reason": "swarm topology — skipping planning LLM call",
            }],
        }

    # Hub-spoke: LLM decides which specialists to call
    llm = get_llm(temperature=settings.temperature_manager)
    prompt = MANAGER_PLAN_PROMPT.format(
        deal_input_json=json.dumps(deal_input, ensure_ascii=False, indent=2),
        memory_context=memory_context[:3000],
    )
    messages = [
        SystemMessage(content=MANAGER_SYSTEM_PROMPT),
        HumanMessage(content=prompt),
    ]

    try:
        raw = llm_invoke(llm, messages, "manager_plan")
        plan = parse_json(raw)
        if not isinstance(plan.get("specialists_needed"), list):
            plan["specialists_needed"] = ["financial", "legal"]
    except Exception as exc:
        logger.warning("Manager plan LLM call failed: %s — defaulting to both", exc)
        plan = {
            "specialists_needed": ["financial", "legal"],
            "rationale": f"Fallback due to error: {exc}",
            "memory_lookup_query_structured": "",
            "memory_lookup_query_semantic": "",
        }

    return {
        "manager_plan": plan,
        "memory_hits_rich": hits_rich,
        "memory_hits_records": hits_records,
        "agent_traces": [{
            "step": 2,
            "actor": "manager_plan",
            "decision": f"dispatch_{'+'.join(plan.get('specialists_needed', ['both']))}",
            "reason": plan.get("rationale", ""),
        }],
    }
