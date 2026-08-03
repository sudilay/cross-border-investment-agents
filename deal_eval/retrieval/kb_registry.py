"""Static metadata about every KB and a lightweight doc-id registry."""
from __future__ import annotations

import json
from pathlib import Path

from deal_eval.config import settings

KB_DEFINITIONS: dict[str, dict] = {
    "kb_past_deals_cases": {
        "owner": "manager",
        "description": "Episodic memory — rich narrative deal case studies",
        "doc_type": "deal_case_study",
    },
    "kb_past_deals_records": {
        "owner": "manager",
        "description": "Episodic memory — short structured deal records",
        "doc_type": "deal_record",
    },
    "kb_financials": {
        "owner": "financial",
        "description": "Target-company financials and sector benchmarks",
        "doc_type": "financial_doc",
    },
    "kb_market_intel": {
        "owner": "financial",
        "description": "Sector reports, comparables, news, forecasts",
        "doc_type": "market_intel",
    },
    "kb_law_EU": {
        "owner": "legal",
        "description": "EU regulations: Taxonomy, CSRD, AIFMD, M&A, FDI",
        "doc_type": "regulation",
    },
    "kb_law_TR": {
        "owner": "legal",
        "description": "Turkish law: SPK, Rekabet Kurumu, YEKDEM, FX rules",
        "doc_type": "regulation",
    },
    "kb_law_US": {
        "owner": "legal",
        "description": "US law: CFIUS, SEC, IRA, state utility, antitrust",
        "doc_type": "regulation",
    },
}

ALL_KB_IDS = list(KB_DEFINITIONS.keys())
LEGAL_KB_IDS = ["kb_law_EU", "kb_law_TR", "kb_law_US"]
FINANCIAL_KB_IDS = ["kb_financials", "kb_market_intel"]
MEMORY_KB_IDS = ["kb_past_deals_cases", "kb_past_deals_records"]


class DocRegistry:
    """Persists a set of known doc_ids per KB to disk (JSON).

    Used by the output guardrail to verify citation existence.
    """

    def __init__(self) -> None:
        self._path = Path(settings.chroma_path) / "registry.json"
        self._data: dict[str, set[str]] = {}
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self._data = {k: set(v) for k, v in raw.items()}

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        serializable = {k: sorted(v) for k, v in self._data.items()}
        self._path.write_text(json.dumps(serializable, indent=2), encoding="utf-8")

    def register(self, kb: str, doc_id: str) -> None:
        self._data.setdefault(kb, set()).add(doc_id)

    def exists(self, kb: str, doc_id: str) -> bool:
        return doc_id in self._data.get(kb, set())

    def all_ids(self, kb: str) -> set[str]:
        return self._data.get(kb, set())

    def register_many(self, kb: str, doc_ids: list[str]) -> None:
        self._data.setdefault(kb, set()).update(doc_ids)


doc_registry = DocRegistry()
