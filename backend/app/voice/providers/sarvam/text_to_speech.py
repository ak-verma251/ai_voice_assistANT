"""Sarvam Bulbul v4 Flash Text-to-Speech (REST, HTTP Stream, and WebSocket) implementation."""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, Optional

from sarvamai import AudioOutput, ErrorResponse, EventResponse
from sarvamai.core.request_options import RequestOptions
from sarvamai.text_to_speech_streaming.socket_client import (
    AsyncTextToSpeechStreamingSocketClient,
)

from ..base import SynthesisResult, TTSAudioFormat
from .client import SarvamClientManager
from .exceptions import (
    SarvamBadRequestError,
    SarvamRateLimitError,
    SarvamStreamError,
    map_sarvam_exception,
)
from .language_config import BULBUL_MODEL, resolve_tts_language_and_speaker

_CONTENT_TYPE_MAP: Dict[TTSAudioFormat, str] = {
    TTSAudioFormat.MP3: "audio/mpeg",
    TTSAudioFormat.WAV: "audio/wav",
    TTSAudioFormat.LINEAR16: "audio/pcm",
    TTSAudioFormat.OPUS: "audio/opus",
    TTSAudioFormat.AAC: "audio/aac",
    TTSAudioFormat.FLAC: "audio/flac",
    TTSAudioFormat.MULAW: "audio/mulaw",
    TTSAudioFormat.ALAW: "audio/alaw",
}

_REST_SAMPLE_RATES = {8000, 16000, 22050, 24000, 32000, 44100, 48000}
_STREAM_SAMPLE_RATES = {8000, 16000, 22050, 24000}
_STREAM_BITRATES = {"32k", "64k", "96k", "128k", "192k"}


def _validate_tts_params(
    text: str,
    *,
    max_chars: int,
    sample_rate: int,
    allowed_sample_rates: set[int],
    audio_format: TTSAudioFormat,
    pace: float,
    pitch: float,
    loudness: float,
    temperature: float,
    bitrate: Optional[str] = None,
) -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        raise SarvamBadRequestError("TTS input text cannot be empty.", error_code="empty_tts_text")
    if len(cleaned) > max_chars:
        raise SarvamBadRequestError(
            f"TTS input text exceeds {max_chars} character limit ({len(cleaned)} chars).",
            error_code="tts_text_too_long",
        )
    if sample_rate not in allowed_sample_rates:
        raise SarvamBadRequestError(
            f"Unsupported sample_rate={sample_rate}. Allowed: {sorted(allowed_sample_rates)}.",
            error_code="invalid_sample_rate",
        )
    if audio_format == TTSAudioFormat.OPUS and sample_rate == 22050:
        raise SarvamBadRequestError(
            "Codec 'opus' is not supported at 22050 Hz; use 8000, 16000, or 24000 Hz.",
            error_code="invalid_opus_sample_rate",
        )
    if not (0.5 <= pace <= 2.0):
        raise SarvamBadRequestError("pace must be between 0.5 and 2.0.", error_code="invalid_pace")
    if not (-0.5 <= pitch <= 0.5):
        raise SarvamBadRequestError("pitch must be between -0.5 and 0.5.", error_code="invalid_pitch")
    if not (0.1 <= loudness <= 2.5):
        raise SarvamBadRequestError("loudness must be between 0.1 and 2.5.", error_code="invalid_loudness")
    if not (0.01 <= temperature <= 1.0):
        raise SarvamBadRequestError("temperature must be between 0.01 and 1.0.", error_code="invalid_temperature")
    if bitrate is not None and bitrate not in _STREAM_BITRATES:
        raise SarvamBadRequestError(
            f"Unsupported output_audio_bitrate='{bitrate}'. Allowed: {sorted(_STREAM_BITRATES)}.",
            error_code="invalid_bitrate",
        )
    return cleaned


class SarvamTextToSpeech:
    """Text-to-Speech client using Sarvam Bulbul v4 Flash."""

    def __init__(self, client_manager: SarvamClientManager) -> None:
        self._client_manager = client_manager

    async def synthesize(
        self,
        text: str,
        *,
        language_code: str,
        speaker: Optional[str] = None,
        audio_format: TTSAudioFormat = TTSAudioFormat.WAV,
        sample_rate: int = 22050,
        pace: float = 1.0,
        pitch: float = 0.0,
        loudness: float = 1.0,
        temperature: float = 0.6,
        enable_preprocessing: Optional[bool] = None,
        dict_id: Optional[str] = None,
    ) -> SynthesisResult:
        """Synthesize complete audio via POST /text-to-speech."""
        settings = self._client_manager.settings
        canonical_lang, resolved_speaker = resolve_tts_language_and_speaker(
            language_code,
            speaker,
            default_speaker_overrides=settings.get_sarvam_default_speaker_overrides(),
        )
        cleaned_text = _validate_tts_params(
            text,
            max_chars=2500,
            sample_rate=sample_rate,
            allowed_sample_rates=_REST_SAMPLE_RATES,
            audio_format=audio_format,
            pace=pace,
            pitch=pitch,
            loudness=loudness,
            temperature=temperature,
        )
        preprocessing = (
            settings.sarvam_tts_enable_preprocessing
            if enable_preprocessing is None
            else enable_preprocessing
        )
        timeout_sec = int(max(1, round(settings.sarvam_rest_timeout_sec)))

        async def _call() -> Any:
            sdk = await self._client_manager.get_sdk_client()
            kwargs: Dict[str, Any] = {
                "text": cleaned_text,
                "language_code": canonical_lang,
                "speaker": resolved_speaker,
                "model": settings.sarvam_tts_model or BULBUL_MODEL,
                "pitch": pitch,
                "pace": pace,
                "loudness": loudness,
                "speech_sample_rate": sample_rate,
                "enable_preprocessing": preprocessing,
                "output_audio_codec": audio_format.value,
                "temperature": temperature,
                "request_options": RequestOptions(timeout_in_seconds=timeout_sec, max_retries=0),
            }
            if dict_id:
                kwargs["dict_id"] = dict_id
            return await sdk.text_to_speech.convert(**kwargs)

        response = await self._client_manager.execute_with_retry("tts.synthesize", _call)
        audios = getattr(response, "audios", None) or []
        if not audios:
            raise SarvamStreamError("Sarvam TTS returned no audio payload.", is_retryable=True)

        audio_bytes = b"".join(base64.b64decode(chunk_b64) for chunk_b64 in audios)
        return SynthesisResult(
            audio_bytes=audio_bytes,
            content_type=_CONTENT_TYPE_MAP[audio_format],
            audio_format=audio_format,
            sample_rate=sample_rate,
            language_code=canonical_lang,
            speaker=resolved_speaker,
            request_id=getattr(response, "request_id", None),
        )

    async def synthesize_stream(
        self,
        text: str,
        *,
        language_code: str,
        speaker: Optional[str] = None,
        audio_format: TTSAudioFormat = TTSAudioFormat.MP3,
        sample_rate: int = 22050,
        bitrate: Optional[str] = None,
        pace: float = 1.0,
        pitch: float = 0.0,
        loudness: float = 1.0,
        temperature: float = 0.6,
        enable_preprocessing: Optional[bool] = None,
        dict_id: Optional[str] = None,
        chunk_size: int = 4096,
    ) -> AsyncIterator[bytes]:
        """Stream progressive binary audio bytes via POST https://api.sarvam.ai/text-to-speech/stream."""
        settings = self._client_manager.settings
        resolved_bitrate = bitrate or settings.sarvam_tts_default_bitrate
        canonical_lang, resolved_speaker = resolve_tts_language_and_speaker(
            language_code,
            speaker,
            default_speaker_overrides=settings.get_sarvam_default_speaker_overrides(),
        )
        cleaned_text = _validate_tts_params(
            text,
            max_chars=3500,
            sample_rate=sample_rate,
            allowed_sample_rates=_STREAM_SAMPLE_RATES,
            audio_format=audio_format,
            pace=pace,
            pitch=pitch,
            loudness=loudness,
            temperature=temperature,
            bitrate=resolved_bitrate,
        )
        preprocessing = (
            settings.sarvam_tts_enable_preprocessing
            if enable_preprocessing is None
            else enable_preprocessing
        )
        timeout_sec = int(max(1, round(settings.sarvam_rest_timeout_sec)))
        secret = settings.get_sarvam_api_key()
        max_retries = settings.sarvam_max_retries
        base_delay = settings.sarvam_retry_base_delay_sec

        for attempt in range(max_retries + 1):
            emitted_any = False
            try:
                sdk = await self._client_manager.get_sdk_client()
                kwargs: Dict[str, Any] = {
                    "text": cleaned_text,
                    "language_code": canonical_lang,
                    "speaker": resolved_speaker,
                    "model": settings.sarvam_tts_model or BULBUL_MODEL,
                    "pitch": pitch,
                    "pace": pace,
                    "loudness": loudness,
                    "speech_sample_rate": sample_rate,
                    "enable_preprocessing": preprocessing,
                    "output_audio_codec": audio_format.value,
                    "output_audio_bitrate": resolved_bitrate,
                    "temperature": temperature,
                    "request_options": RequestOptions(
                        timeout_in_seconds=timeout_sec,
                        chunk_size=chunk_size,
                        max_retries=0,
                    ),
                }
                if dict_id:
                    kwargs["dict_id"] = dict_id

                async for chunk in sdk.text_to_speech.convert_stream(**kwargs):
                    if chunk:
                        emitted_any = True
                        yield chunk
                return
            except (GeneratorExit, asyncio.CancelledError):
                raise
            except Exception as exc:
                mapped = map_sarvam_exception(exc, secret=secret)
                # Only retry before any audio bytes were yielded to the client.
                if emitted_any or not mapped.is_retryable or attempt >= max_retries:
                    if mapped is exc:
                        raise
                    raise mapped from exc
                delay = (
                    mapped.retry_after_sec
                    if isinstance(mapped, SarvamRateLimitError) and mapped.retry_after_sec is not None
                    else min(base_delay * (2**attempt), 10.0)
                )
                await asyncio.sleep(delay)

    @asynccontextmanager
    async def connect_ws_stream(
        self,
        *,
        language_code: str,
        speaker: Optional[str] = None,
        audio_format: TTSAudioFormat = TTSAudioFormat.MP3,
        sample_rate: int = 22050,
        bitrate: Optional[str] = None,
        pace: float = 1.0,
        pitch: float = 0.0,
        loudness: float = 1.0,
        temperature: float = 0.6,
        enable_preprocessing: Optional[bool] = None,
        dict_id: Optional[str] = None,
    ) -> AsyncIterator["SarvamWebSocketTTSSession"]:
        """Open bidirectional Bulbul v4 Flash WebSocket for incremental LLM-chunk TTS."""
        settings = self._client_manager.settings
        resolved_bitrate = bitrate or settings.sarvam_tts_default_bitrate
        canonical_lang, resolved_speaker = resolve_tts_language_and_speaker(
            language_code,
            speaker,
            default_speaker_overrides=settings.get_sarvam_default_speaker_overrides(),
        )
        _validate_tts_params(
            "validate",
            max_chars=2500,
            sample_rate=sample_rate,
            allowed_sample_rates=_STREAM_SAMPLE_RATES,
            audio_format=audio_format,
            pace=pace,
            pitch=pitch,
            loudness=loudness,
            temperature=temperature,
            bitrate=resolved_bitrate,
        )
        preprocessing = (
            settings.sarvam_tts_enable_preprocessing
            if enable_preprocessing is None
            else enable_preprocessing
        )
        secret = settings.get_sarvam_api_key()
        try:
            sdk = await self._client_manager.get_sdk_client()
            async with self._client_manager.open_sdk_websocket(
                sdk=sdk,
                path="/text-to-speech/ws",
                params={
                    "model": settings.sarvam_tts_model or BULBUL_MODEL,
                    "send_completion_event": True,
                },
                socket_cls=AsyncTextToSpeechStreamingSocketClient,
                fallback_connect=sdk.text_to_speech_streaming.connect,
            ) as ws:
                await ws.configure(
                    target_language_code=canonical_lang,
                    speaker=resolved_speaker,
                    pitch=pitch,
                    pace=pace,
                    loudness=loudness,
                    speech_sample_rate=sample_rate,
                    enable_preprocessing=preprocessing,
                    output_audio_codec=audio_format.value,
                    output_audio_bitrate=resolved_bitrate,
                    dict_id=dict_id,
                    temperature=temperature,
                )
                yield SarvamWebSocketTTSSession(ws=ws, secret=secret)
        except (GeneratorExit, asyncio.CancelledError):
            raise
        except Exception as exc:
            mapped = map_sarvam_exception(exc, secret=secret)
            if mapped is exc:
                raise
            raise mapped from exc


class SarvamWebSocketTTSSession:
    """Thin async helper over Bulbul WebSocket streaming socket."""

    def __init__(self, *, ws: Any, secret: str) -> None:
        self._ws = ws
        self._secret = secret

    async def send_text(self, text_chunk: str) -> None:
        cleaned = (text_chunk or "").strip()
        if not cleaned:
            return
        if len(cleaned) > 2500:
            raise SarvamBadRequestError(
                "WebSocket TTS chunk exceeds 2,500 character limit.",
                error_code="tts_chunk_too_long",
            )
        await self._ws.convert(cleaned)

    async def flush(self) -> None:
        await self._ws.flush()

    async def iter_audio_chunks(self) -> AsyncIterator[bytes]:
        try:
            async for message in self._ws:
                if isinstance(message, AudioOutput):
                    yield base64.b64decode(message.data.audio)
                elif isinstance(message, ErrorResponse):
                    msg = getattr(message.data, "message", "Unknown Sarvam TTS WebSocket error")
                    raise SarvamStreamError(msg, is_retryable=False)
                elif isinstance(message, EventResponse):
                    if getattr(message.data, "event_type", None) == "final":
                        return
        except (GeneratorExit, asyncio.CancelledError):
            raise
        except Exception as exc:
            mapped = map_sarvam_exception(exc, secret=self._secret)
            if mapped is exc:
                raise
            raise mapped from exc
