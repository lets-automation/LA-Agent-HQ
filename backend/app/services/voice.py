"""Voice notes: local speech-to-text with faster-whisper (Gujarati, Hindi, English and more). Nothing leaves the
server; the model is downloaded once to FILES_DIR/models/whisper on first use."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)

_model: Any = None
_lock = asyncio.Lock()


class VoiceError(Exception):
    """Plain-language problem."""


def _load() -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:  # dev machines without the package
        raise VoiceError("Voice notes need the faster-whisper package (it's in the Docker image).") from exc
    s = get_settings()
    root = Path(s.files_dir) / "models" / "whisper"
    root.mkdir(parents=True, exist_ok=True)
    return WhisperModel(s.voice_model, device="cpu", compute_type="int8", download_root=str(root))


def _transcribe_sync(data: bytes, suffix: str) -> tuple[str, str]:
    global _model
    if _model is None:
        _model = _load()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(data)
        path = f.name
    try:
        segments, info = _model.transcribe(path, vad_filter=True, beam_size=1)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return text, getattr(info, "language", "") or ""
    finally:
        Path(path).unlink(missing_ok=True)


TRANSCRIBE_TIMEOUT_S = 300


async def transcribe(data: bytes, *, suffix: str = ".ogg") -> tuple[str, str]:
    """(text, detected language). Raises VoiceError."""
    if not get_settings().voice_transcription:
        raise VoiceError("Voice notes are turned off (VOICE_TRANSCRIPTION=false).")
    if not data:
        raise VoiceError("The voice note was empty.")
    async with _lock:  # one transcription at a time (CPU-heavy)
        try:
            text, lang = await asyncio.wait_for(asyncio.to_thread(_transcribe_sync, data, suffix), timeout=TRANSCRIBE_TIMEOUT_S)
        except TimeoutError as exc:
            raise VoiceError("That voice note took too long to transcribe. Try a shorter one, or type it.") from exc
        except VoiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("transcription failed")
            raise VoiceError("I couldn't understand that voice note. Please try again or type it.") from exc
    if not text:
        raise VoiceError("I couldn't hear any words in that voice note.")
    return text, lang
