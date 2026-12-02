"""Sarvam Saaras v4 REST Speech-to-Text implementation."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sarvamai.core.request_options import RequestOptions

from ..base import STTMode, TranscriptResult, TranscriptSegment
from .client import SarvamClientManager
from .exceptions import SarvamBadRequestError
from .language_config import (
    HUNARLINK_DOMAIN_KEYTERMS,
    SAARAS_MODEL,
    canonicalize_language_code,
    to_sarvam_stt_language_code,
    validate_keyterms,
)

_MIME_BY_EXTENSION: Dict[str, str] = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "opus": "audio/opus",
    "webm": "audio/webm",
    "flac": "audio/flac",
    "aac": "audio/aac",
    "m4a": "audio/mp4",
    "pcm": "audio/pcm",
}


def _guess_mime_type(filename: str, input_audio_codec: Optional[str]) -> str:
    codec = (input_audio_codec or "").strip().lower()
    if codec in {"pcm_s16le", "pcm_l16", "pcm_raw"}:
        return "audio/pcm"
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    return _MIME_BY_EXTENSION.get(ext, "audio/wav")


class SarvamSpeechToText:
    """REST Speech-to-Text client using Sarvam Saaras v4."""

    def __init__(self, client_manager: SarvamClientManager) -> None:
        self._client_manager = client_manager

    async def transcribe(
        self,
        audio_bytes: bytes,
        *,
        language_code: str = "auto",
        mode: STTMode = STTMode.TRANSCRIBE,
        input_audio_codec: Optional[str] = None,
        keyterms: Optional[List[str]] = None,
        with_timestamps: bool = False,
        filename: str = "audio.wav",
        timeout_sec: Optional[float] = None,
    ) -> TranscriptResult:
        """Transcribe short recordings (<30s) via POST /speech-to-text using saaras:v4."""
        if not audio_bytes:
            raise SarvamBadRequestError("Audio payload is empty.", error_code="empty_audio")

        settings = self._client_manager.settings
        sarvam_lang = to_sarvam_stt_language_code(language_code, for_realtime_ws=False)
        explicit_lang = None if sarvam_lang == "unknown" else sarvam_lang

        resolved_keyterms = keyterms
        if resolved_keyterms is None and settings.sarvam_stt_enable_keyterms:
            resolved_keyterms = list(HUNARLINK_DOMAIN_KEYTERMS)
        validated_keyterms = validate_keyterms(resolved_keyterms)

        mime_type = _guess_mime_type(filename, input_audio_codec)
        request_timeout = int(max(1, round(timeout_sec or settings.sarvam_rest_timeout_sec)))

        async def _call() -> Any:
            sdk = await self._client_manager.get_sdk_client()
            kwargs: Dict[str, Any] = {
                "file": (filename, audio_bytes, mime_type),
                "model": settings.sarvam_stt_model or SAARAS_MODEL,
                "mode": mode.value,
                "language_code": sarvam_lang,
                # SDK internal retries are disabled because execute_with_retry handles bounded retries.
                "request_options": RequestOptions(timeout_in_seconds=request_timeout, max_retries=0),
            }
            if input_audio_codec:
                kwargs["input_audio_codec"] = input_audio_codec
            if validated_keyterms:
                kwargs["keyterms"] = validated_keyterms
            if with_timestamps:
                kwargs["timestamp_granularity"] = (
                    "segment" if mode == STTMode.TRANSLATE else "word"
                )
            return await sdk.speech_to_text.transcribe(**kwargs)

        response = await self._client_manager.execute_with_retry("stt.transcribe", _call)

        raw_detected = getattr(response, "language_code", None)
        detected_language = (
            canonicalize_language_code(raw_detected) if raw_detected else explicit_lang
        )

        segments: List[TranscriptSegment] = []
        raw_words = getattr(response, "words", None) or []
        raw_segments = getattr(response, "segments", None) or []
        for item in raw_words or raw_segments:
            segments.append(
                TranscriptSegment(
                    text=getattr(item, "text", ""),
                    start=getattr(item, "start", None),
                    end=getattr(item, "end", None),
                )
            )

        return TranscriptResult(
            text=(getattr(response, "transcript", "") or "").strip(),
            detected_language=detected_language,
            language_confidence=getattr(response, "language_probability", None),
            mode=mode,
            request_id=getattr(response, "request_id", None),
            segments=segments,
            raw_metadata={"model": settings.sarvam_stt_model},
        )
