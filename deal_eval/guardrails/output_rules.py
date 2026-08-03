"""Deterministic output guardrail — no LLM calls."""
from __future__ import annotations

import re

# PII patterns — kept tight to avoid false positives on financial numbers
_PII_PATTERNS = [
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),          # email
    re.compile(r"\+[1-9]\d{0,2}[\s\-]\d{3,4}[\s\-]\d{3,4}[\s\-]\d{4,6}"),       # E.164: +1 555 123 4567
    re.compile(r"\(\d{3}\)\s*\d{3}[\s\-]\d{4}"),                                  # US: (555) 123-4567
    re.compile(r"\b\d{2}/\d{3}/\d{5}/\d{3}/\d{2}\b"),                            # DE Steuer-ID
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),                                          # US SSN
    re.compile(r"(?<!\d)\d{11}(?!\d)"),                                             # TR TC kimlik (exactly 11 digits)
]

VALID_DECISIONS = {
    "APPROVE", "APPROVE_WITH_CONDITIONS", "REJECT",
    "INSUFFICIENT_INFO", "BLOCKED_BY_INPUT_GUARDRAIL",
}


def validate_output(verdict: dict, doc_registry) -> tuple[bool, list[str]]:
    """Return (passed, violations)."""
    violations: list[str] = []

    # 1. Required fields present
    for field in ("query_id", "decision", "confidence", "risk_score", "manager_rationale"):
        if field not in verdict:
            violations.append(f"Missing required field: {field}")

    if violations:
        return False, violations

    # 2. Decision valid
    if verdict.get("decision") not in VALID_DECISIONS:
        violations.append(f"Invalid decision: {verdict.get('decision')!r}")

    # 3. Confidence in [0, 1]
    conf = verdict.get("confidence")
    if conf is None:
        violations.append("confidence is null or missing")
        conf = -1.0
    elif not isinstance(conf, (int, float)):
        violations.append(f"confidence must be numeric, got {type(conf).__name__}")
        conf = -1.0
    elif not (0.0 <= conf <= 1.0):
        violations.append(f"confidence out of range [0,1]: {conf}")

    # 4. Confidence floor — only flag absurdly low values, do NOT force decision change.
    # A low-confidence REJECT or AWC is still a valid verdict (e.g. offshore wind REJECT
    # at conf=0.20 is correct even if uncertain). Only block truly broken outputs.
    if conf < 0.15 and verdict.get("decision") not in ("INSUFFICIENT_INFO", "BLOCKED_BY_INPUT_GUARDRAIL"):
        violations.append(f"confidence {conf:.2f} extremely low (<0.15) for a definitive decision")

    # 5. Risk score in [0, 100]
    rs = verdict.get("risk_score")
    if rs is None:
        violations.append("risk_score is null or missing")
    elif not isinstance(rs, (int, float)):
        violations.append(f"risk_score must be numeric, got {type(rs).__name__}")
    elif not (0 <= rs <= 100):
        violations.append(f"risk_score out of range [0,100]: {rs}")

    # 6. Citation existence check
    citations = verdict.get("citations", [])
    # deal_input references (e.g. financial_indicators) are not KB docs — exclude from checks
    kb_citations = [c for c in citations if c.get("kb", "") != "deal_input"]

    if verdict.get("decision") not in ("BLOCKED_BY_INPUT_GUARDRAIL", "INSUFFICIENT_INFO"):
        if len(kb_citations) < 1:
            violations.append(f"Too few KB citations: {len(kb_citations)} (min 1)")
        for cit in kb_citations:
            kb = cit.get("kb", "")
            doc_id = cit.get("doc_id", "")
            if doc_id and not doc_registry.exists(kb, doc_id):
                violations.append(f"Citation doc_id not found in registry: {kb}/{doc_id}")

    # 7. Memory write integrity (if present)
    mw = verdict.get("memory_writes", {})
    if mw:
        new_record = mw.get("new_record")
        if new_record:
            for req in ("sector", "jurisdiction_target", "deal_type", "outcome"):
                if req not in new_record or not new_record[req]:
                    violations.append(f"memory_writes.new_record missing field: {req}")

    # 8. PII scan on manager_rationale
    rationale = verdict.get("manager_rationale", "")
    for pat in _PII_PATTERNS:
        if pat.search(rationale):
            violations.append(f"PII pattern detected in manager_rationale: {pat.pattern}")

    passed = len(violations) == 0
    return passed, violations
