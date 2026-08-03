"""Conditional edge routing functions."""
from __future__ import annotations

from deal_eval.state import DealEvaluationState


def after_input_guardrail(state: DealEvaluationState) -> str:
    if state.get("input_guardrail_passed", False):
        return "continue"
    return "blocked"


def after_manager_plan(state: DealEvaluationState):
    """Return list of Send objects or a single node name."""
    from langgraph.types import Send

    plan = state.get("manager_plan", {})
    specialists = plan.get("specialists_needed", ["financial", "legal"])

    sends = []
    if "financial" in specialists:
        sends.append(Send("financial_analyst", state))
    if "legal" in specialists:
        sends.append(Send("legal_officer", state))

    # Always dispatch at least financial
    if not sends:
        sends = [Send("financial_analyst", state), Send("legal_officer", state)]

    return sends


_GUARDRAIL_MAX_RETRIES = 1  # must match output_guardrail.MAX_RETRIES


def after_output_guardrail(state: DealEvaluationState) -> str:
    passed = state.get("output_guardrail_passed", False)
    retry_count = state.get("retry_count", 0)

    if passed:
        return "pass"
    # retry_count == 1 means the node just scheduled one retry (not yet exhausted)
    # retry_count > MAX_RETRIES means the node set the sentinel for "done failing"
    if retry_count <= _GUARDRAIL_MAX_RETRIES:
        return "retry"
    return "fail"
