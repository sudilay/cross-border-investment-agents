"""Memory READ logic — retrieves relevant past deals at task start."""
from __future__ import annotations

import logging

from deal_eval.retrieval.retriever import format_chunks_for_prompt, retrieve

logger = logging.getLogger(__name__)

# Renewable sector canonical names for structured lookup
SECTOR_MAP: dict[str, str] = {
    "wind": "onshore_wind",
    "offshore": "offshore_wind",
    "solar": "solar_pv",
    "battery": "battery_storage",
    "storage": "battery_storage",
    "hydro": "small_hydro",
    "hydrogen": "green_hydrogen",
    "biomass": "biogas",
    "biogas": "biogas",
    "geothermal": "geothermal",
    "ev": "ev_charging",
    "charging": "ev_charging",
    "heat": "heat_pumps_industrial",
    "floating": "floating_solar",
    "grid": "grid_software",
    "waste": "waste_to_energy",
    "repowering": "wind_repowering",
    "rooftop": "solar_pv",
}


def _infer_sector(thesis: str, company: str) -> str | None:
    combined = (thesis + " " + company).lower()
    for keyword, sector in SECTOR_MAP.items():
        if keyword in combined:
            return sector
    return None


def read_memory(deal_input: dict) -> tuple[list[dict], list[dict]]:
    """Return (hits_rich, hits_records) from memory KBs.

    hits_rich  — narrative case studies from kb_past_deals_cases
    hits_records — structured records from kb_past_deals_records
    """
    thesis = deal_input.get("thesis", "")
    company = deal_input.get("target_company", "")
    jurisdictions = deal_input.get("jurisdictions", [])
    primary_jurisdiction = jurisdictions[0] if jurisdictions else ""

    sector = _infer_sector(thesis, company)

    # Query 1: structured metadata filter on kb_past_deals_records
    records_filter: dict = {}
    if sector:
        records_filter["sector"] = sector
    if primary_jurisdiction:
        records_filter["jurisdiction_target"] = primary_jurisdiction

    semantic_query = (
        f"{company} {thesis} {' '.join(jurisdictions)} renewable energy investment"
    )

    hits_records_docs = retrieve(
        kb="kb_past_deals_records",
        query=semantic_query,
        metadata_filter=records_filter if records_filter else None,
        k=5,
    )
    # Fallback: if no results with filter, query without
    if not hits_records_docs and records_filter:
        hits_records_docs = retrieve(
            kb="kb_past_deals_records",
            query=semantic_query,
            k=5,
        )

    # Query 2: semantic search on kb_past_deals_cases — exclude superseded
    hits_cases_docs = retrieve(
        kb="kb_past_deals_cases",
        query=semantic_query,
        metadata_filter={"superseded": False},
        k=3,
    )

    def _doc_to_dict(doc) -> dict:
        return {
            "doc_id": doc.metadata.get("doc_id", ""),
            "kb": doc.metadata.get("kb", ""),
            "content": doc.page_content[:800],
            "metadata": {k: v for k, v in doc.metadata.items() if k not in ("chunk_index", "source_file")},
        }

    hits_rich = [_doc_to_dict(d) for d in hits_cases_docs]
    hits_records = [_doc_to_dict(d) for d in hits_records_docs]

    return hits_rich, hits_records


def format_memory_for_prompt(hits_rich: list[dict], hits_records: list[dict]) -> tuple[str, str]:
    """Format memory hits as prompt-ready strings."""
    records_str = "\n\n".join(
        f"[{h['doc_id']}] {h['content'][:400]}" for h in hits_records
    ) or "No relevant past records found."

    cases_str = "\n\n".join(
        f"[{h['doc_id']}] {h['content'][:600]}" for h in hits_rich
    ) or "No relevant case studies found."

    return cases_str, records_str
