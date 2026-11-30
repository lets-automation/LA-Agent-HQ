"""Knowledge base: chunk documents, embed, store, search (pgvector on Postgres, numpy cosine on SQLite)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass

from sqlalchemy import delete, select, text

from app.db import tenancy
from app.db.session import sessionmaker
from app.models import DocStatus, KnowledgeChunk, KnowledgeDoc
from app.rag.embeddings import get_embedder
from app.services import files as files_svc

log = logging.getLogger(__name__)

CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200
KNOWLEDGE_EXTS = {".pdf", ".docx", ".xlsx", ".md", ".txt", ".csv"}


def chunk_text(text_: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split text into ~size-char chunks on paragraph boundaries, with overlap (from la-agent-office, tested there)."""
    text_ = re.sub(r"\n{3,}", "\n\n", text_.replace("\r\n", "\n")).strip()
    if not text_:
        return []
    paras = [p.strip() for p in text_.split("\n\n") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paras:
        while len(para) > size:  # hard-split very long paragraphs
            head, para = para[:size], para[size - overlap :]
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.append(head)
        if buf and len(buf) + len(para) + 2 > size:
            chunks.append(buf)
            buf = buf[-overlap:] + "\n\n" + para if overlap else para
        else:
            buf = f"{buf}\n\n{para}" if buf else para
    if buf:
        chunks.append(buf)
    return chunks


async def ingest_doc(doc_id: int) -> None:
    """(Re)index one document: extract text, chunk, embed, store. Marks the doc ready or failed."""
    async with sessionmaker()() as db:
        doc = await db.get(KnowledgeDoc, doc_id)
        if doc is None:
            return
        doc.status, doc.error = DocStatus.processing, None
        await db.commit()
        path, filename = doc.path, doc.filename
    try:
        data = files_svc.resolve(path).read_bytes()
        content = files_svc.extract_text(filename, data) or ""
        chunks = chunk_text(content)
        if not chunks:
            raise ValueError("No text found in this file (scanned PDFs need OCR first).")
        embedder = get_embedder()
        vectors = await asyncio.to_thread(embedder.embed_passages, chunks)  # CPU work off the event loop
    except Exception as exc:  # noqa: BLE001 — report on the document, never crash the caller
        log.warning("ingest of doc %s failed: %s", doc_id, exc)
        async with sessionmaker()() as db:
            doc = await db.get(KnowledgeDoc, doc_id)
            if doc is not None:
                doc.status, doc.error = DocStatus.failed, str(exc)[:500] or exc.__class__.__name__
                await db.commit()
        return
    async with sessionmaker()() as db:
        doc = await db.get(KnowledgeDoc, doc_id)
        if doc is None:
            return
        await db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.doc_id == doc_id))
        db.add_all(KnowledgeChunk(doc_id=doc_id, idx=i, text=c, embedding=v) for i, (c, v) in enumerate(zip(chunks, vectors, strict=True)))
        doc.status, doc.chars, doc.chunk_count, doc.embedder = DocStatus.ready, len(content), len(chunks), embedder.name
        await db.commit()
    log.info("indexed %s: %d chunks", filename, len(chunks))


@dataclass
class Hit:
    doc_id: int
    title: str
    chunk: int
    text: str
    score: float


async def search(query: str, k: int = 5) -> list[Hit]:
    """Top-k chunks for a query among ready documents indexed with the current embedder."""
    if not query.strip():
        return []
    embedder = get_embedder()
    qv = await asyncio.to_thread(embedder.embed_query, query)
    async with sessionmaker()() as db:
        if db.bind.dialect.name == "postgresql":
            rows = await db.execute(
                text(
                    "SELECT c.doc_id, d.title, c.idx, c.text, 1 - (c.embedding <=> CAST(:q AS vector)) AS score "
                    "FROM knowledge_chunk c JOIN knowledge_doc d ON d.id = c.doc_id "
                    "WHERE d.status = 'ready' AND d.embedder = :emb AND (CAST(:cid AS INTEGER) IS NULL OR d.company_id = :cid) "
                    "ORDER BY c.embedding <=> CAST(:q AS vector) LIMIT :k"
                ),
                {"q": json.dumps(qv), "emb": embedder.name, "k": k, "cid": tenancy.current_company.get()},
            )
            return [Hit(r.doc_id, r.title, r.idx, r.text, round(float(r.score), 3)) for r in rows]
        rows = (await db.execute(
            select(KnowledgeChunk.doc_id, KnowledgeDoc.title, KnowledgeChunk.idx, KnowledgeChunk.text, KnowledgeChunk.embedding)
            .join(KnowledgeDoc, KnowledgeDoc.id == KnowledgeChunk.doc_id)
            .where(KnowledgeDoc.status == DocStatus.ready, KnowledgeDoc.embedder == embedder.name)
        )).all()  # fmt: skip
    if not rows:
        return []
    import numpy as np

    sims = np.asarray([r.embedding for r in rows], dtype=np.float32) @ np.asarray(qv, dtype=np.float32)
    best = np.argsort(-sims)[:k]
    return [Hit(rows[i].doc_id, rows[i].title, rows[i].idx, rows[i].text, round(float(sims[i]), 3)) for i in best]


def format_hits(hits: list[Hit]) -> str:
    """Numbered context blocks the model can cite as [source: <title>]."""
    if not hits:
        return "No matching documents in the knowledge base. Don't invent facts; say what's missing."
    return "\n\n".join(f"[{i}] source: {h.title} (relevance {h.score})\n{h.text}" for i, h in enumerate(hits, 1))
