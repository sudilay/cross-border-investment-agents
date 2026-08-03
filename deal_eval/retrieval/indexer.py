"""Indexes markdown KB docs into Chroma collections.

Usage:
    python -m deal_eval.retrieval.indexer --kb kb_law_EU
    python -m deal_eval.retrieval.indexer --all
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import frontmatter
from langchain_core.documents import Document

from deal_eval.config import get_embeddings, settings
from deal_eval.retrieval.chroma_client import invalidate_cache
from deal_eval.retrieval.kb_registry import ALL_KB_IDS, doc_registry

logger = logging.getLogger(__name__)

TARGET_CHUNK_TOKENS = 300
OVERLAP_TOKENS = 50


def _rough_token_count(text: str) -> int:
    return len(text) // 4  # ~4 chars per token


def _chunk_markdown(text: str, base_metadata: dict) -> list[Document]:
    """Split by ## headers, then token-limit each chunk."""
    chunks: list[Document] = []

    # Split on ## or ### headers (keep the header with its content)
    sections = re.split(r"(?m)^(#{1,3} .+)$", text)

    current_header = ""
    current_body = ""

    def _flush(header: str, body: str) -> None:
        full = (header + "\n" + body).strip()
        if not full:
            return
        tokens = _rough_token_count(full)
        if tokens <= TARGET_CHUNK_TOKENS:
            meta = {**base_metadata, "section": header.strip("# ").strip()}
            chunks.append(Document(page_content=full, metadata=meta))
        else:
            # Split large sections by paragraph
            paragraphs = [p.strip() for p in full.split("\n\n") if p.strip()]
            buf = ""
            for para in paragraphs:
                candidate = (buf + "\n\n" + para).strip() if buf else para
                if _rough_token_count(candidate) > TARGET_CHUNK_TOKENS and buf:
                    meta = {**base_metadata, "section": header.strip("# ").strip()}
                    chunks.append(Document(page_content=buf, metadata=meta))
                    # overlap: keep last sentence(s)
                    sentences = buf.split(". ")
                    overlap_text = ". ".join(sentences[-2:]) if len(sentences) > 2 else buf[-200:]
                    buf = overlap_text + "\n\n" + para
                else:
                    buf = candidate
            if buf:
                meta = {**base_metadata, "section": header.strip("# ").strip()}
                chunks.append(Document(page_content=buf, metadata=meta))

    for part in sections:
        if re.match(r"^#{1,3} ", part):
            _flush(current_header, current_body)
            current_header = part
            current_body = ""
        else:
            current_body += part

    _flush(current_header, current_body)
    return chunks


def _serialize_metadata(meta: dict) -> dict:
    """Chroma requires metadata values to be str, int, float, or bool."""
    out = {}
    for k, v in meta.items():
        if isinstance(v, list):
            out[k] = ",".join(str(x) for x in v)
        elif isinstance(v, (str, int, float, bool)):
            out[k] = v
        elif v is None:
            out[k] = ""
        else:
            out[k] = str(v)
    return out


def index_kb(kb_id: str, force: bool = False) -> int:
    """Index all markdown docs in the KB directory into Chroma. Returns doc count."""
    kbs_path = Path(settings.kbs_path)
    kb_dir = kbs_path / kb_id
    if not kb_dir.exists():
        logger.warning("KB directory not found: %s", kb_dir)
        return 0

    md_files = list(kb_dir.glob("*.md"))
    if not md_files:
        logger.warning("No .md files in %s", kb_dir)
        return 0

    logger.info("Indexing %s (%d files)…", kb_id, len(md_files))

    from langchain_chroma import Chroma

    embeddings = get_embeddings()
    chroma_path = str(Path(settings.chroma_path) / kb_id)

    # Drop + recreate if force
    if force:
        import shutil
        if Path(chroma_path).exists():
            shutil.rmtree(chroma_path)
        invalidate_cache(kb_id)

    all_docs: list[Document] = []
    all_doc_ids: list[str] = []

    for md_file in md_files:
        try:
            post = frontmatter.load(str(md_file))
        except Exception as exc:
            logger.warning("Could not parse %s: %s", md_file.name, exc)
            continue

        meta = _serialize_metadata(dict(post.metadata))
        doc_id = meta.get("doc_id", md_file.stem)
        meta["doc_id"] = doc_id
        meta["kb"] = kb_id
        meta["source_file"] = md_file.name

        chunks = _chunk_markdown(post.content, meta)
        for i, chunk in enumerate(chunks):
            chunk.metadata["chunk_index"] = i
        all_docs.extend(chunks)
        all_doc_ids.append(doc_id)

    if not all_docs:
        return 0

    # Build Chroma store from documents
    store = Chroma.from_documents(
        documents=all_docs,
        embedding=embeddings,
        collection_name=kb_id,
        persist_directory=chroma_path,
    )
    invalidate_cache(kb_id)

    doc_registry.register_many(kb_id, all_doc_ids)
    doc_registry.save()

    logger.info("  → %d chunks from %d docs indexed into %s", len(all_docs), len(all_doc_ids), kb_id)
    return len(all_doc_ids)


def index_all(force: bool = False) -> dict[str, int]:
    results = {}
    for kb_id in ALL_KB_IDS:
        results[kb_id] = index_kb(kb_id, force=force)
    return results
