from __future__ import annotations

import operator
from typing import Annotated, TypedDict


class DealEvaluationState(TypedDict, total=False):
    # ── Input ────────────────────────────────────────────────────────────────
    query_id: str
    deal_input: dict

    # ── Input guardrail ───────────────────────────────────────────────────────
    input_guardrail_passed: bool
    input_guardrail_violations: list[str]

    # ── Manager planning ─────────────────────────────────────────────────────
    # {"specialists_needed": ["financial","legal"],
    #  "rationale": "...",
    #  "memory_lookup_query_structured": "...",
    #  "memory_lookup_query_semantic": "..."}
    manager_plan: dict

    # ── Memory results ────────────────────────────────────────────────────────
    memory_hits_rich: list[dict]     # kb_past_deals_cases
    memory_hits_records: list[dict]  # kb_past_deals_records

    # ── Specialist findings ───────────────────────────────────────────────────
    financial_findings: dict | None
    legal_findings: dict | None

    # ── Trace — operator.add so parallel nodes APPEND rather than overwrite ──
    agent_traces: Annotated[list[dict], operator.add]

    # ── Verdict ───────────────────────────────────────────────────────────────
    verdict: dict | None

    # ── Metrics ───────────────────────────────────────────────────────────────
    metrics: dict

    # ── Output guardrail ──────────────────────────────────────────────────────
    output_guardrail_passed: bool
    output_guardrail_violations: list[str]
    retry_count: int  # max 1
