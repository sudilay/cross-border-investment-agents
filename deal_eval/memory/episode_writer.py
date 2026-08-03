"""Memory WRITE / FORGET logic — persists new deals and supersedes stale cases."""
from __future__ import annotations

import datetime
import json
import logging
from pathlib import Path

from deal_eval.config import settings

logger = logging.getLogger(__name__)

_CURRENT_YEAR = datetime.date.today().year


def _kbs_path() -> Path:
    return Path(settings.kbs_path)


def write_record(deal_input: dict, verdict: dict) -> str | None:
    """Write a short record to kb_past_deals_records. Returns doc_id or None."""
    mw = verdict.get("memory_writes", {})
    rec = mw.get("new_record") if mw else None
    if not rec:
        return None

    query_id = deal_input.get("query_id", "UNKNOWN")
    year = _CURRENT_YEAR
    # Use max existing sequence number + 1 to avoid collisions when files are deleted/gap exists
    import re as _re
    existing = list((_kbs_path() / "kb_past_deals_records").glob("REC-*.md"))
    max_seq = max(
        (int(m.group(1)) for f in existing for m in [_re.match(r"REC-\d+-(\d+)\.md", f.name)] if m),
        default=0,
    )
    seq = max_seq + 1
    doc_id = f"REC-{year}-{seq:03d}"

    outcome = rec.get("outcome", verdict.get("decision", "unknown")).lower().replace(" ", "_")
    sector = rec.get("sector", "unknown")
    jurisdiction = rec.get("jurisdiction_target", deal_input.get("jurisdictions", ["?"])[0])
    deal_type = rec.get("deal_type", deal_input.get("deal_type", "unknown"))
    ticket = rec.get("ticket_size_eur_m", deal_input.get("ticket_size_eur", 0) // 1_000_000)
    risk_score = rec.get("risk_score", verdict.get("risk_score", 50))
    tags = rec.get("tags", [sector, jurisdiction])

    content = f"""---
doc_id: {doc_id}
kb: kb_past_deals_records
doc_type: deal_record
sector: {sector}
jurisdiction_target: {jurisdiction}
deal_type: {deal_type}
ticket_size_eur_m: {ticket}
year: {year}
outcome: {outcome}
risk_score: {risk_score}
tags: [{', '.join(tags)}]
superseded: false
---

# {doc_id}

**Target:** {deal_input.get('target_company', 'Unknown')}
**Sector:** {sector}
**Ticket:** €{ticket}m for deal ({deal_type})
**Risk score:** {risk_score}/100
**Outcome:** {outcome.upper()}
**Rationale summary:** {verdict.get('manager_rationale', '')[:300]}
**Closed:** {year}-auto. **Query ID:** {query_id}
"""
    out_path = _kbs_path() / "kb_past_deals_records" / f"{doc_id}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    logger.info("Wrote memory record: %s", doc_id)

    # Register in doc registry
    from deal_eval.retrieval.kb_registry import doc_registry
    doc_registry.register("kb_past_deals_records", doc_id)
    doc_registry.save()

    # Incrementally add to Chroma
    try:
        from langchain_core.documents import Document
        from deal_eval.retrieval.chroma_client import get_vectorstore
        store = get_vectorstore("kb_past_deals_records")
        if store:
            doc = Document(
                page_content=content,
                metadata={"doc_id": doc_id, "kb": "kb_past_deals_records",
                          "sector": sector, "jurisdiction_target": jurisdiction,
                          "outcome": outcome, "year": year, "risk_score": risk_score,
                          "superseded": False},
            )
            store.add_documents([doc])
    except Exception as exc:
        logger.warning("Could not add record to Chroma: %s", exc)

    return doc_id


def write_case(deal_input: dict, verdict: dict) -> str | None:
    """Write a rich case study to kb_past_deals_cases. Returns doc_id or None."""
    mw = verdict.get("memory_writes", {})
    case_data = mw.get("new_case") if mw else None

    # Decision: only write if notable
    decision = verdict.get("decision", "")
    is_notable = (
        decision == "REJECT"
        or (case_data and case_data.get("write", True))
    )
    if not is_notable:
        return None

    year = _CURRENT_YEAR
    import re as _re
    existing = list((_kbs_path() / "kb_past_deals_cases").glob("CASE-*.md"))
    max_seq = max(
        (int(m.group(1)) for f in existing for m in [_re.match(r"CASE-\d+-(\d+)\.md", f.name)] if m),
        default=0,
    )
    seq = max_seq + 1
    doc_id = f"CASE-{year}-{seq:02d}"

    sector = case_data.get("sector", "unknown") if case_data else "unknown"
    jurisdiction = case_data.get("jurisdiction_target", deal_input.get("jurisdictions", ["?"])[0]) if case_data else deal_input.get("jurisdictions", ["?"])[0]
    outcome = decision.lower().replace("_", "_")
    rationale = verdict.get("manager_rationale", "")
    top_risks = verdict.get("top_risks", [])
    conditions = verdict.get("required_conditions", [])

    content = f"""---
doc_id: {doc_id}
kb: kb_past_deals_cases
doc_type: deal_case_study
sector: {sector}
jurisdiction_target: {jurisdiction}
deal_type: {deal_input.get('deal_type', 'unknown')}
ticket_size_eur_m: {deal_input.get('ticket_size_eur', 0) // 1_000_000}
year: {year}
outcome: {outcome}
follow_up_outcome: pending
tags: [{sector}, {jurisdiction}]
superseded: false
---

# {doc_id}: {deal_input.get('target_company', 'Unknown')} — {deal_input.get('deal_type', 'unknown').replace('_', ' ')} ({year})

## Context
{deal_input.get('thesis', 'No thesis provided.')}

## Key risks identified
{chr(10).join(f'- {r}' for r in top_risks) if top_risks else 'No specific risks flagged.'}

## Decision and conditions
Decision: {decision}
{chr(10).join(f'- {c}' for c in conditions) if conditions else 'No conditions required.'}

## IC rationale (summary)
{rationale[:600]}

## Lessons learned
Auto-generated case from agentic evaluation. Review and update after follow-up.
"""
    out_path = _kbs_path() / "kb_past_deals_cases" / f"{doc_id}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    logger.info("Wrote memory case: %s", doc_id)

    from deal_eval.retrieval.kb_registry import doc_registry
    doc_registry.register("kb_past_deals_cases", doc_id)
    doc_registry.save()

    return doc_id


def maybe_supersede(verdict: dict, llm_call_fn=None) -> list[str]:
    """Run LLM-based supersede check. Returns list of superseded doc_ids."""
    mw = verdict.get("memory_writes", {})
    if not mw:
        return []
    superseded = mw.get("superseded_doc_ids", [])
    if not superseded:
        return []

    # Mark each superseded case in its frontmatter
    import frontmatter
    kb_dir = _kbs_path() / "kb_past_deals_cases"
    updated = []
    for doc_id in superseded:
        md_path = kb_dir / f"{doc_id}.md"
        if md_path.exists():
            try:
                # 1. Update .md frontmatter
                post = frontmatter.load(str(md_path))
                post.metadata["superseded"] = True
                with open(md_path, "w", encoding="utf-8") as f:
                    f.write(frontmatter.dumps(post))
                # 2. Remove from Chroma so it is excluded from future semantic searches
                try:
                    from deal_eval.retrieval.chroma_client import get_vectorstore
                    store = get_vectorstore("kb_past_deals_cases")
                    if store:
                        store._collection.delete(where={"doc_id": {"$eq": doc_id}})
                except Exception as chroma_exc:
                    logger.warning("Could not remove %s from Chroma: %s", doc_id, chroma_exc)
                updated.append(doc_id)
                logger.info("Marked %s as superseded (frontmatter + Chroma)", doc_id)
            except Exception as exc:
                logger.warning("Could not supersede %s: %s", doc_id, exc)

    return updated
