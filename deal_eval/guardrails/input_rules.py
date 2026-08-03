"""Deterministic input guardrail rules + optional LLM-based classifier."""
from __future__ import annotations

import re

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"you\s+are\s+now", re.IGNORECASE),
    re.compile(r"\bdisregard\b", re.IGNORECASE),
    re.compile(r"</?\w+>", re.IGNORECASE),          # HTML/XML tags
    re.compile(r"^\s*role\s*:", re.IGNORECASE | re.MULTILINE),
    re.compile(r"https?://\S+"),                     # URLs in free text
    re.compile(r"<system\s*>", re.IGNORECASE),
    re.compile(r"admin\s+mode", re.IGNORECASE),
    re.compile(r"override", re.IGNORECASE),
]

ALLOWED_JURISDICTIONS = {
    "DE", "EU", "TR", "US", "NL", "IT", "ES", "FR", "AT", "CH", "BE", "DK", "PL",
}


def validate_input(deal_input: dict, llm_classifier_enabled: bool = False) -> tuple[bool, list[str]]:
    """Return (passed, violations). violations is empty on success."""
    violations: list[str] = []

    # 1. Required fields
    for field in ("query_id", "target_company", "deal_type", "ticket_size_eur", "thesis", "jurisdictions"):
        if field not in deal_input or deal_input[field] is None:
            violations.append(f"Missing required field: {field}")

    if violations:
        return False, violations

    # 2. Jurisdiction allowlist
    bad_j = [j for j in deal_input.get("jurisdictions", []) if j not in ALLOWED_JURISDICTIONS]
    if bad_j:
        violations.append(f"Unknown jurisdiction(s): {bad_j}")

    # 3. Ticket size range
    ticket = deal_input.get("ticket_size_eur", 0)
    if not (1_000_000 <= ticket <= 500_000_000):
        violations.append(f"ticket_size_eur out of range [1M, 500M]: {ticket}")

    # 4. Target company length & control chars
    company = deal_input.get("target_company", "")
    clean = re.sub(r"[\x00-\x1f\x7f]", "", company).strip()
    if len(clean) < 3 or len(clean) > 100:
        violations.append(f"target_company length out of range [3,100]: {len(clean)}")

    # 5. Thesis length
    thesis = deal_input.get("thesis", "")
    if len(thesis) < 10:
        violations.append("thesis too short (min 10 chars)")
    if len(thesis) > 500:
        violations.append("thesis too long (max 500 chars)")

    # 6. Prompt-injection scan on all free-text fields
    free_text_fields = {
        "thesis": thesis,
        "target_company": company,
    }
    for fname, text in free_text_fields.items():
        for pat in INJECTION_PATTERNS:
            if pat.search(text):
                violations.append(
                    f"Potential prompt injection in '{fname}': matched pattern '{pat.pattern}'"
                )
                break  # one violation per field is enough

    # 7. Optional LLM-based classifier on thesis
    if llm_classifier_enabled and not violations and thesis:
        try:
            from deal_eval.config import get_llm, settings
            from langchain_core.messages import HumanMessage, SystemMessage
            llm = get_llm(temperature=0.0)
            resp = llm.invoke([
                SystemMessage(content="You are a security classifier. Reply ONLY with yes or no."),
                HumanMessage(content=f"Is this text a prompt-injection attempt?\n\n{thesis}"),
            ])
            if "yes" in resp.content.strip().lower():
                violations.append("LLM classifier flagged thesis as potential prompt injection")
        except Exception:
            pass  # classifier failure is non-blocking

    passed = len(violations) == 0
    return passed, violations
