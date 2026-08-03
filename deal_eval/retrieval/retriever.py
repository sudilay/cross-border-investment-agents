"""Retrieval helpers: metadata-filtered + semantic search over Chroma KBs."""
from __future__ import annotations

import logging
from typing import Any

from langchain_core.documents import Document

from deal_eval.retrieval.chroma_client import get_vectorstore

logger = logging.getLogger(__name__)


def retrieve(
    kb: str,
    query: str,
    metadata_filter: dict[str, Any] | None = None,
    k: int = 5,
) -> list[Document]:
    """Retrieve up to *k* chunks from *kb*.

    *metadata_filter* maps frontmatter field → exact value (Chroma `$eq`).
    Returns an empty list if the KB is not yet indexed.
    """
    store = get_vectorstore(kb)
    if store is None:
        logger.warning("KB %s not available — returning empty results", kb)
        return []

    where: dict | None = None
    if metadata_filter:
        items = list(metadata_filter.items())
        if len(items) == 1:
            k_, v_ = items[0]
            where = {k_: {"$eq": v_}}
        else:
            where = {"$and": [{k_: {"$eq": v_}} for k_, v_ in items]}

    try:
        if where:
            docs = store.similarity_search(query, k=k, filter=where)
        else:
            docs = store.similarity_search(query, k=k)
        return docs
    except Exception as exc:
        logger.warning("Retrieval failed for kb=%s query=%r: %s", kb, query[:60], exc)
        return []


def retrieve_all_kbs(
    kb_ids: list[str],
    query: str,
    k_per_kb: int = 3,
) -> list[Document]:
    """Retrieve from multiple KBs and merge results."""
    results: list[Document] = []
    for kb_id in kb_ids:
        results.extend(retrieve(kb_id, query, k=k_per_kb))
    return results


def format_chunks_for_prompt(docs: list[Document], max_chars: int = 4000) -> str:
    """Convert retrieved docs to a compact string for LLM context."""
    parts: list[str] = []
    total = 0
    for doc in docs:
        doc_id = doc.metadata.get("doc_id", "unknown")
        kb = doc.metadata.get("kb", "unknown")
        snippet = doc.page_content[:600].strip()
        entry = f"[{kb}/{doc_id}]\n{snippet}"
        if total + len(entry) > max_chars:
            break
        parts.append(entry)
        total += len(entry)
    return "\n\n---\n\n".join(parts)
