"""Thin wrapper around Chroma / LangChain-Chroma."""
from __future__ import annotations

import logging
from pathlib import Path

from deal_eval.config import get_embeddings, settings

logger = logging.getLogger(__name__)

_store_cache: dict[str, object] = {}


def get_vectorstore(kb_id: str):
    """Return a LangChain Chroma vectorstore for *kb_id*, creating it if needed."""
    if kb_id in _store_cache:
        return _store_cache[kb_id]

    try:
        from langchain_chroma import Chroma
        embeddings = get_embeddings()
        path = str(Path(settings.chroma_path) / kb_id)
        store = Chroma(
            collection_name=kb_id,
            embedding_function=embeddings,
            persist_directory=path,
        )
        _store_cache[kb_id] = store
        return store
    except Exception as exc:
        logger.warning("Could not load Chroma for %s: %s", kb_id, exc)
        return None


def invalidate_cache(kb_id: str | None = None) -> None:
    if kb_id:
        _store_cache.pop(kb_id, None)
    else:
        _store_cache.clear()
