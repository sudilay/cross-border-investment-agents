"""Output guardrail node — deterministic; no LLM calls."""
from __future__ import annotations

import logging

from deal_eval.guardrails.output_rules import validate_output
from deal_eval.retrieval.kb_registry import doc_registry
from deal_eval.state import DealEvaluationState

logger = logging.getLogger(__name__)

MAX_RETRIES = 1


def run(state: DealEvaluationState) -> dict:
    cfg = state.get("_config", {})
    enabled = cfg.get("enable_output_guardrail", True)
    verdict = state.get("verdict", {})
    retry_count = state.get("retry_count", 0)

    if not enabled:
        return {
            "output_guardrail_passed": True,
            "output_guardrail_violations": [],
            "agent_traces": [{
                "step": 100, "actor": "output_guardrail",
                "decision": "skipped", "reason": "guardrail disabled by config",
            }],
        }

    if not verdict:
        return {
            "output_guardrail_passed": False,
            "output_guardrail_violations": ["No verdict to validate"],
            "retry_count": retry_count,
            "agent_traces": [{
                "step": 100, "actor": "output_guardrail",
                "decision": "fail", "reason": "missing verdict",
            }],
        }

    passed, violations = validate_output(verdict, doc_registry)

    # If failed and we have retries left, signal retry
    if not passed and retry_count < MAX_RETRIES:
        logger.warning("Output guardrail violations (retry %d): %s", retry_count + 1, violations)
        # Inject violation info into verdict for the retry
        updated_verdict = {**verdict, "_guardrail_violations": violations}
        return {
            "output_guardrail_passed": False,
            "output_guardrail_violations": violations,
            "verdict": updated_verdict,
            "retry_count": retry_count + 1,
            "agent_traces": [{
                "step": 100, "actor": "output_guardrail",
                "decision": "retry",
                "reason": f"violations: {'; '.join(violations)}",
            }],
        }

    if not passed:
        logger.error("Output guardrail final fail (no retries left): %s", violations)
        final_verdict = {
            **verdict,
            "_guardrail_violations": violations,
            "_guardrail_status": "FAILED_NO_RETRY",
        }
        # Increment past MAX_RETRIES so the router stops retrying
        return {
            "output_guardrail_passed": False,
            "output_guardrail_violations": violations,
            "verdict": final_verdict,
            "retry_count": MAX_RETRIES + 1,
            "agent_traces": [{
                "step": 100, "actor": "output_guardrail",
                "decision": "fail_final", "reason": f"violations: {'; '.join(violations)}",
            }],
        }

    return {
        "output_guardrail_passed": True,
        "output_guardrail_violations": [],
        "retry_count": retry_count,
        "agent_traces": [{
            "step": 100, "actor": "output_guardrail",
            "decision": "pass", "reason": "all checks passed",
        }],
    }
