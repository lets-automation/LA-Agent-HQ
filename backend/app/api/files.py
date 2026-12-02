"""Upload files into chats (text is extracted for the model) and download them again."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.db.session import get_db
from app.models import Role, UploadedFile, User
from app.services import files as files_svc
from app.services import ratelimit

router = APIRouter(prefix="/api/files", tags=["files"])


class FileOut(BaseModel):
    id: int
    filename: str
    mime: str
    size: int
    has_text: bool


def _with_ext(filename: str, mime: str) -> str:
    """Keep the name, fix the extension after an image was re-encoded (photo.heic-like names stay readable)."""
    ext = {"image/jpeg": ".jpg", "image/png": ".png"}.get(mime)
    if not ext or filename.lower().endswith((ext, ".jpeg" if ext == ".jpg" else ext)):
        return filename
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    return stem + ext


@router.post("", response_model=FileOut, status_code=201)
async def upload(file: UploadFile, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> FileOut:
    await ratelimit.enforce(f"upload:{user.id}", 30, 60, "Too many uploads in a minute. Wait a moment and try again.")
    filename = (file.filename or "file").replace("\\", "/").split("/")[-1][:255]
    data = await file.read()
    if not data:
        raise HTTPException(400, "That file is empty.")
    mime = files_svc.guess_mime(filename, file.content_type)
    try:
        if mime in files_svc.IMAGE_TYPES:  # phone photos are often 5-12 MB: shrink to what the model accepts
            data, mime = await asyncio.to_thread(files_svc.fit_image, data, mime)
            filename = _with_ext(filename, mime)
        rel = files_svc.store(filename, data)
    except files_svc.FileRejected as exc:
        raise HTTPException(400, str(exc)) from exc
    # PDF/Word/Excel parsing is CPU-bound: keep it off the event loop so the API stays responsive.
    text = None if mime in files_svc.IMAGE_TYPES else await asyncio.to_thread(files_svc.extract_text, filename, data)
    if mime not in files_svc.IMAGE_TYPES and not text:
        raise HTTPException(400, f"Couldn't read any text from {filename}. If it's a scanned PDF, upload images of the pages instead.")
    row = UploadedFile(user_id=user.id, filename=filename, mime=mime, size=len(data), path=rel, text=text)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return FileOut(id=row.id, filename=row.filename, mime=row.mime, size=row.size, has_text=bool(row.text))


@router.get("/{file_id}")
async def download(file_id: int, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)) -> FileResponse:
    row = await db.get(UploadedFile, file_id)
    if row is None or (row.user_id != user.id and user.role != Role.admin):
        raise HTTPException(404, "File not found.")
    return FileResponse(files_svc.resolve(row.path), media_type=row.mime, filename=row.filename)
