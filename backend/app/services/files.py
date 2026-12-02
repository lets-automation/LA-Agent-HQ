"""Uploaded files: safe storage under FILES_DIR and text extraction (pdf/docx/xlsx/csv/txt/md)."""

from __future__ import annotations

import base64
import csv
import io
import logging
import mimetypes
import secrets
from pathlib import Path

from app.config import get_settings
from app.db.base import utcnow

log = logging.getLogger(__name__)

IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".html", ".xml", ".yaml", ".yml", ".log"}
DOC_EXTS = {".pdf", ".docx", ".xlsx"}
ALLOWED_EXTS = TEXT_EXTS | DOC_EXTS | {".png", ".jpg", ".jpeg", ".gif", ".webp"}
# Cap extracted text per file so one upload can't eat the whole context/budget.
MAX_TEXT_CHARS = 200_000
# Images sent to the model: the API refuses images over 5 MB (and scales anything bigger than ~1568 px anyway).
IMAGE_MAX_SIDE = 1568
IMAGE_MAX_BYTES = 3_500_000  # base64 adds a third, so this stays under the 5 MB limit


class FileRejected(ValueError):
    """Upload refused; message is user-facing."""


def files_root() -> Path:
    root = Path(get_settings().files_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve(rel_path: str) -> Path:
    """Absolute path for a stored relative path, refusing anything outside FILES_DIR."""
    root = files_root()
    p = (root / rel_path).resolve()
    if not p.is_relative_to(root):
        raise FileRejected("Invalid file path.")
    return p


def guess_mime(filename: str, given: str | None) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".docx":
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if ext == ".xlsx":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return mimetypes.guess_type(filename)[0] or given or "application/octet-stream"


def store(filename: str, data: bytes, subdir: str = "uploads") -> str:
    """Write bytes under FILES_DIR/<subdir>/YYYY/MM/ with a random name; returns the relative path."""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise FileRejected(f"File type {ext or '(none)'} isn't supported. Use PDF, Word, Excel, images or text files.")
    max_bytes = get_settings().max_upload_mb * 1024 * 1024
    if len(data) > max_bytes:
        raise FileRejected(f"File is too big (max {get_settings().max_upload_mb} MB).")
    now = utcnow()
    rel = f"{subdir}/{now:%Y/%m}/{secrets.token_hex(8)}{ext}"
    path = resolve(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel


def extract_text(filename: str, data: bytes) -> str | None:
    """Plain text from a document, or None for images/unsupported. Never raises."""
    ext = Path(filename).suffix.lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            pages = [f"[Page {i + 1}]\n{(p.extract_text() or '').strip()}" for i, p in enumerate(reader.pages)]
            text = "\n\n".join(pages)
        elif ext == ".docx":
            import docx

            d = docx.Document(io.BytesIO(data))
            parts = [p.text for p in d.paragraphs if p.text.strip()]
            for table in d.tables:
                for row in table.rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
            text = "\n".join(parts)
        elif ext == ".xlsx":
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            out: list[str] = []
            for ws in wb.worksheets:
                out.append(f"[Sheet: {ws.title}]")
                for row in ws.iter_rows(values_only=True):
                    if any(v is not None for v in row):
                        out.append(" | ".join("" if v is None else str(v) for v in row))
            text = "\n".join(out)
        elif ext == ".csv":
            rows = csv.reader(io.StringIO(data.decode("utf-8", errors="replace")))
            text = "\n".join(" | ".join(r) for r in rows)
        elif ext in TEXT_EXTS:
            text = data.decode("utf-8", errors="replace")
        else:
            return None
    except Exception:  # noqa: BLE001 — corrupt files just yield no text
        log.warning("text extraction failed for %s", filename, exc_info=True)
        return ""
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + f"\n\n[… truncated: file is longer than {MAX_TEXT_CHARS:,} characters]"
    return text


def fit_image(data: bytes, mime: str) -> tuple[bytes, str]:
    """Shrink a photo to what the model can take (≤ IMAGE_MAX_SIDE px, ≤ IMAGE_MAX_BYTES). Small images pass through
    unchanged. Returns (bytes, mime); raises FileRejected for files that aren't readable images. CPU-bound: call it
    in a thread from async code."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as probe:
            w, h = probe.size
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise FileRejected("That image couldn't be read. Try a JPG or PNG.") from exc
    if len(data) <= IMAGE_MAX_BYTES and max(w, h) <= IMAGE_MAX_SIDE:
        return data, mime
    with Image.open(io.BytesIO(data)) as im:
        im.seek(0)  # animated GIF/WebP: first frame
        img = ImageOps.exif_transpose(im)
        img.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
        keep_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        for quality in (85, 75, 60, 45):
            buf = io.BytesIO()
            if keep_alpha:
                img.convert("RGBA").save(buf, format="PNG", optimize=True)
                out, out_mime = buf.getvalue(), "image/png"
            else:
                img.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
                out, out_mime = buf.getvalue(), "image/jpeg"
            if len(out) <= IMAGE_MAX_BYTES:
                return out, out_mime
            if keep_alpha:  # a huge transparent PNG: drop transparency and try JPEG sizes
                keep_alpha = False
    return out, out_mime


def image_block(rel_path: str, mime: str) -> dict[str, object]:
    """Messages-API image content block for a stored image (older, oversized uploads are shrunk on the fly)."""
    data, mime = fit_image(resolve(rel_path).read_bytes(), mime)
    return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}}
