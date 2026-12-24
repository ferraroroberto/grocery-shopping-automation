"""Clients for the two external audio services the routers lean on.

Two things live here, both shared by more than one router:

* the **voice-transcriber session-API proxy** — the sibling voice-transcriber
  webapp owns hardened recording: 1 s chunks are streamed and archived to disk
  the moment they arrive (recoverable if the phone dies), whisper runs rolling
  partials over SSE, /finish returns the canonical transcript, and
  /retranscribe recovers a saved take. Rather than duplicate any of that,
  grocery proxies the recording lifecycle to it on loopback. The VT middleware
  bypasses loopback callers, so no token is needed; its certificate is not
  checked on loopback. The phone only ever talks to grocery's own origin
  — no CORS, no second tunnel.
* **one-shot transcription** via the local-llm-hub's transcribe role (parakeet
  + whisper failover), used by the audio-transcribe and product-search routers.
"""

import asyncio
import functools
import logging
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import UploadFile

from app.api_common import inventory_error
from src.remote_bind import is_loopback
from src.request_timing import TimedExecutor
from src.safe_files.safe_body import limited_upload
from src.store.data import CONFIG
from src.voice.transcribe_client import (
    TRANSCRIBE_TIMEOUT_S,
    FfmpegMissingError,
    TranscriptionError,
    transcode_to_wav,
    transcribe,
)

#: The largest recording or chunk a caller may send; a voice note is far below it.
MAX_AUDIO_BYTES = 64 * 1024 * 1024

# Transcoding and transcription block a thread for up to minutes, so they get
# their own small pool instead of starving the event loop's shared default one.
AUDIO_POOL = TimedExecutor("audio", 2)


def voice_url() -> str:
    return CONFIG["audio_audit"].get("voice_transcriber_url", "https://127.0.0.1:8443").rstrip("/")


def vt_client(read_timeout: float | None = 600.0) -> httpx.AsyncClient:
    """AsyncClient for the voice-transcriber proxy. Factored out so tests can
    inject an httpx.MockTransport. read_timeout is None for the long-lived SSE
    stream (a walk can run >10 min) and bounded for unary calls."""
    url = voice_url()
    return httpx.AsyncClient(
        base_url=url,
        # The recorder's certificate never names a loopback address, so it is
        # checked only when the audio leaves this machine.
        verify=not is_loopback(urlsplit(url).hostname),
        timeout=httpx.Timeout(connect=5.0, read=read_timeout, write=600.0, pool=5.0),
    )


async def vt_request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    """Forward one unary request to the voice-transcriber webapp.

    Connection failures map to 502 (recorder down → the audio view shows the
    banner); a VT 4xx (unknown session, no chunks) propagates as-is so the
    client gets the meaningful detail; a VT 5xx collapses to 502.
    """
    try:
        async with vt_client() as client:
            resp = await client.request(method, path, **kwargs)
    except httpx.RequestError as exc:
        raise inventory_error(502, f"voice-transcriber unreachable at {voice_url()}: {exc}") from exc
    if resp.status_code >= 400:
        status = resp.status_code if resp.status_code < 500 else 502
        raise inventory_error(status, f"voice-transcriber error {resp.status_code}: {resp.text[:300]}")
    return resp


async def transcode_and_transcribe(file: UploadFile, *, feature: str, prompt: str | None = None) -> str:
    """Read `file`, transcode to WAV, and transcribe it via the hub transcribe role.

    Shared by ``/api/product-search/transcribe`` and ``/api/audio/transcribe``:
    both read the upload, transcode with an ffmpeg-missing fallback to the
    raw bytes, call ``transcribe()``, and translate a
    ``TranscriptionError`` into a 502. ``prompt`` (and the Spanish-forcing
    ``language``, always taken from config) is the only thing the two call
    sites differ on.
    """
    cfg = CONFIG["audio_audit"]
    audio_bytes = await limited_upload(file, MAX_AUDIO_BYTES)
    if not audio_bytes:
        raise inventory_error(400, "empty audio file")
    # whisper-server only decodes WAV/PCM and 400s on the webm/mp4 that browser
    # MediaRecorder produces — transcode first. Fall back to the raw bytes only
    # if ffmpeg is unavailable (still correct for a genuine WAV upload).
    filename, mime = "audio.wav", "audio/wav"
    try:
        audio_bytes = await asyncio.get_running_loop().run_in_executor(AUDIO_POOL, transcode_to_wav, audio_bytes)
    except FfmpegMissingError:
        logging.getLogger(__name__).warning(
            "ffmpeg missing — posting raw audio to whisper (works only for WAV uploads)"
        )
        filename = file.filename or "audio.webm"
        mime = file.content_type or "audio/webm"
    except TranscriptionError as exc:
        raise inventory_error(502, str(exc)) from exc
    try:
        # transcribe() blocks for up to TRANSCRIBE_TIMEOUT_S, so it runs in a worker thread.
        return await asyncio.get_running_loop().run_in_executor(AUDIO_POOL, functools.partial(
            transcribe,
            audio_bytes,
            whisper_url=cfg["whisper_url"],
            feature=feature,
            # No model → the hub applies roles.audio.transcribe (parakeet primary
            # + whisper failover) rather than pinning a single backend.
            # Force Spanish: with no language, whisper-large-v3-turbo sometimes
            # *translates* a Spanish clip to English. The stores are Spanish, so
            # we always want the Spanish term. (Same language the audio-audit uses.)
            language=cfg.get("language", "es"),
            filename=filename,
            mime=mime,
            timeout=TRANSCRIBE_TIMEOUT_S,
            temperature=0.0,
            prompt=prompt,
        ))
    except TranscriptionError as exc:
        raise inventory_error(502, str(exc)) from exc
