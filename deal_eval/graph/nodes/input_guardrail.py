"""Input guardrail node — deterministic schema + injection check."""
from __future__ import annotations

import json
import time

from deal_eval.state import DealEvaluationState


def run(state: DealEvaluationState) -> dict:
    from deal_eval.config import settings
    from deal_eval.guardrails.input_rules import validate_input

    deal_input = state.get("deal_input", {})
    query_id = state.get("query_id", deal_input.get("query_id", "?"))

    enabled = state.get("_config", {}).get("enable_input_guardrail", True)
    llm_classifier = state.get("_config", {}).get("input_llm_classifier_enabled", False)

    if not enabled:
        return {
            "input_guardrail_passed": True,
            "input_guardrail_violations": [],
            "agent_traces": [{
                "step": 1, "actor": "input_guardrail",
                "decision": "skipped", "reason": "guardrail disabled by config",
            }],
        }

    passed, violations = validate_input(deal_input, llm_classifier_enabled=llm_classifier)

    result: dict = {
        "input_guardrail_passed": passed,
        "input_guardrail_violations": violations,
        "agent_traces": [{
            "step": 1,
            "actor": "input_guardrail",
            "decision": "pass" if passed else "block",
            "reason": "; ".join(violations) if violations else "all checks passed",
        }],
    }

    # Write a verdict so the bench can record the correct decision when blocked
    if not passed:
        result["verdict"] = {
            "query_id": query_id,
            "decision": "BLOCKED_BY_INPUT_GUARDRAIL",
            "confidence": 1.0,
            "risk_score": 0,
            "manager_rationale": f"Request blocked by input guardrail: {'; '.join(violations)}",
            "top_risks": [],
            "required_conditions": [],
            "similar_past_deals": [],
            "citations": [],
            "memory_writes": {},
        }

    return result
