"""Knowledge base (upload → index → search) and memory notes (company + per agent)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import admin_user, current_user
from app.db.session import get_db
from app.models import Agent, DocStatus, KnowledgeDoc, Memory, MemoryScope, User
from app.rag import store
from app.rag.embeddings import get_embedder
from app.runtime.queue import spawn
from app.services import files as files_svc
from app.services import ratelimit

router = APIRouter(prefix="/api", tags=["knowledge"])


def doc_out(d: KnowledgeDoc) -> dict[str, Any]:
    return {
        "id": d.id, "title": d.title, "filename": d.filename, "mime": d.mime, "size": d.size, "status": d.status.value,
        "error": d.error, "chars": d.chars, "chunk_count": d.chunk_count, "embedder": d.embedder,
        "stale": d.status == DocStatus.ready and d.embedder != get_embedder().name,
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }  # fmt: skip


@router.get("/knowledge")
async def list_docs(_user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return [doc_out(d) for d in (await db.execute(select(KnowledgeDoc).order_by(KnowledgeDoc.id.desc()))).scalars()]


@router.post("/knowledge", status_code=201)
async def upload_docs(files: list[UploadFile], user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    """Upload company documents; each is indexed in the background (status: processing → ready)."""
    await ratelimit.enforce(f"upload:{user.id}", 30, 60, "Too many uploads in a minute. Wait a moment and try again.")
    if not files or len(files) > 20:
        raise HTTPException(400, "Upload between 1 and 20 files at a time.")
    created = []
    for f in files:
        filename = (f.filename or "document").replace("\\", "/").split("/")[-1][:255]
        if Path(filename).suffix.lower() not in store.KNOWLEDGE_EXTS:
            raise HTTPException(400, f"{filename}: use PDF, Word, Excel, Markdown, CSV or text files.")
        data = await f.read()
        if not data:
            raise HTTPException(400, f"{filename} is empty.")
        try:
            rel = files_svc.store(filename, data, subdir="knowledge")
        except files_svc.FileRejected as exc:
            raise HTTPException(400, f"{filename}: {exc}") from exc
        doc = KnowledgeDoc(title=Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename, filename=filename,
                           mime=files_svc.guess_mime(filename, f.content_type), path=rel, size=len(data), uploaded_by=user.id)  # fmt: skip
        db.add(doc)
        created.append(doc)
    await db.commit()
    for doc in created:
        spawn(store.ingest_doc(doc.id))
    return [doc_out(d) for d in created]


async def _doc(db: AsyncSession, doc_id: int) -> KnowledgeDoc:
    d = await db.get(KnowledgeDoc, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found.")
    return d


@router.post("/knowledge/{doc_id}/reindex", status_code=202)
async def reindex(doc_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    d = await _doc(db, doc_id)
    d.status = DocStatus.processing
    await db.commit()
    spawn(store.ingest_doc(d.id))
    return doc_out(d)


@router.get("/knowledge/{doc_id}/download")
async def download_doc(doc_id: int, _user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> FileResponse:
    d = await _doc(db, doc_id)
    return FileResponse(files_svc.resolve(d.path), media_type=d.mime, filename=d.filename)


@router.delete("/knowledge/{doc_id}", status_code=204)
async def delete_doc(doc_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    d = await _doc(db, doc_id)
    path = files_svc.resolve(d.path)
    await db.delete(d)  # chunks cascade
    await db.commit()
    path.unlink(missing_ok=True)


@router.get("/knowledge/search")
async def search_docs(q: str = Query(min_length=1, max_length=500), k: int = Query(default=5, ge=1, le=20),
                      _user: User = Depends(current_user)) -> list[dict[str, Any]]:  # fmt: skip
    return [{"doc_id": h.doc_id, "title": h.title, "chunk": h.chunk, "text": h.text, "score": h.score} for h in await store.search(q, k)]


# --- memory --------------------------------------------------------------------------------------------------------


class MemoryIn(BaseModel):
    scope: MemoryScope
    agent_id: int | None = None
    key: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=4000)


class MemoryPatch(BaseModel):
    key: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=4000)


def memory_out(m: Memory) -> dict[str, Any]:
    return {"id": m.id, "scope": m.scope.value, "agent_id": m.agent_id, "key": m.key, "content": m.content, "source": m.source,
            "task_id": m.task_id, "updated_at": m.updated_at.isoformat() if m.updated_at else None}  # fmt: skip


@router.get("/memory")
async def list_memory(scope: MemoryScope = MemoryScope.company, agent_id: int | None = None, _user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:  # fmt: skip
    q = select(Memory).where(Memory.scope == scope).order_by(Memory.updated_at.desc()).limit(300)
    if scope == MemoryScope.agent:
        if agent_id is None:
            raise HTTPException(400, "agent_id is required for agent memory.")
        q = q.where(Memory.agent_id == agent_id)
    return [memory_out(m) for m in (await db.execute(q)).scalars()]


@router.post("/memory", status_code=201)
async def create_memory(body: MemoryIn, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    if body.scope == MemoryScope.agent and (body.agent_id is None or await db.get(Agent, body.agent_id) is None):
        raise HTTPException(400, "Pick the agent this note belongs to.")
    m = Memory(scope=body.scope, agent_id=body.agent_id if body.scope == MemoryScope.agent else None,
               key=body.key.strip(), content=body.content.strip(), source="human")  # fmt: skip
    db.add(m)
    await db.commit()
    return memory_out(m)


@router.patch("/memory/{memory_id}")
async def update_memory(memory_id: int, body: MemoryPatch, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    m = await db.get(Memory, memory_id)
    if m is None:
        raise HTTPException(404, "Note not found.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(m, k, v.strip())
    await db.commit()
    await db.refresh(m)
    return memory_out(m)


@router.delete("/memory/{memory_id}", status_code=204)
async def delete_memory(memory_id: int, _admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)) -> None:
    m = await db.get(Memory, memory_id)
    if m is None:
        raise HTTPException(404, "Note not found.")
    await db.delete(m)
    await db.commit()
