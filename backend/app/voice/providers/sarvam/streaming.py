"""Sarvam Saaras v4 Realtime Streaming Speech-to-Text WebSocket session."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any, AsyncIterator, Dict, Optional

from sarvamai.speech_to_text_realtime_streaming.socket_client import (
    AsyncSpeechToTextRealtimeStreamingSocketClient,
)
from sarvamai.types import (
    RealtimeAudioInput,
    RealtimeConfigUpdate,
    RealtimeConfigUpdated,
    RealtimeEnd,
    RealtimeError,
    RealtimeFlush,
    RealtimePing,
    RealtimeSessionBegin,
    RealtimeSessionEnd,
    RealtimeSpeechEnd,
    RealtimeTranscriptFinal,
    RealtimeTranscriptPartial,
    RealtimeVadSpeechEnd,
    RealtimeVadSpeechStart,
)

from ..base import (
    AudioStreamConfig,
    StreamingSTTSession,
    StreamingTranscriptEvent,
    STTMode,
)
from .client import SarvamClientManager
from .exceptions import (
    SarvamAuthenticationError,
    SarvamBadRequestError,
    SarvamRateLimitError,
    SarvamStreamError,
    map_sarvam_exception,
)
from .language_config import (
    HUNARLINK_DOMAIN_KEYTERMS,
    SAARAS_MODEL,
    canonicalize_language_code,
    to_sarvam_stt_language_code,
    validate_keyterms,
)

# Sarvam Realtime WS fast mode caps each audio_input frame at 16,000 raw bytes.
_MAX_AUDIO_FRAME_BYTES = 16_000


class SarvamStreamingSTTSession(StreamingSTTSession):
    """Async context-managed session over `wss://api.sarvam.ai/speech-to-text-realtime/ws`."""

    def __init__(
        self,
        client_manager: SarvamClientManager,
        config: AudioStreamConfig,
    ) -> None:
        self._client_manager = client_manager
        self._config = config
        self._ctx_mgr: Any = None
        self._ws: Any = None
        self._closed = False

    async def __aenter__(self) -> "SarvamStreamingSTTSession":
        settings = self._client_manager.settings
        secret = settings.get_sarvam_api_key()
        if self._config.sample_rate not in (8000, 16000):
            raise SarvamBadRequestError(
                f"Sarvam streaming STT supports sample_rate 8000 or 16000 (got {self._config.sample_rate}).",
                error_code="invalid_sample_rate",
            )
        if self._config.encoding not in {"linear16", "linear32", "mulaw", "alaw"}:
            raise SarvamBadRequestError(
                f"Sarvam realtime streaming STT requires mono PCM encoding (got '{self._config.encoding}').",
                error_code="invalid_audio_encoding",
            )

        sarvam_lang = to_sarvam_stt_language_code(self._config.language_code, for_realtime_ws=True)
        keyterms = self._config.keyterms
        if not keyterms and settings.sarvam_stt_enable_keyterms:
            keyterms = list(HUNARLINK_DOMAIN_KEYTERMS)
        validated_keyterms = validate_keyterms(keyterms)

        connect_kwargs: Dict[str, Any] = {
            "language_code": sarvam_lang,
            "model": settings.sarvam_stt_model or SAARAS_MODEL,
            "stream_type": self._config.stream_type or settings.sarvam_stt_stream_type,
            "mode": self._config.mode.value,
            "endpointing": self._config.endpointing,
            "encoding": self._config.encoding,
            "sample_rate": str(self._config.sample_rate),
            "return_timestamps": "true" if self._config.return_timestamps else "false",
        }
        if self._config.prompt:
            connect_kwargs["prompt"] = self._config.prompt
        if validated_keyterms:
            # SDK expects keyterms as a JSON-encoded array string on realtime WS connect().
            connect_kwargs["keyterms"] = json.dumps(validated_keyterms, ensure_ascii=False)
        if self._config.vad_threshold is not None:
            connect_kwargs["threshold"] = str(self._config.vad_threshold)
        if self._config.prefix_padding_ms is not None:
            connect_kwargs["prefix_padding_ms"] = str(self._config.prefix_padding_ms)
        if self._config.silence_duration_ms is not None:
            connect_kwargs["silence_duration_ms"] = str(self._config.silence_duration_ms)
        if self._config.min_speech_duration_ms is not None:
            connect_kwargs["min_speech_duration_ms"] = str(self._config.min_speech_duration_ms)

        connect_timeout = settings.sarvam_stream_connect_timeout_sec
        retries = settings.sarvam_max_retries
        base_delay = settings.sarvam_retry_base_delay_sec

        for attempt in range(retries + 1):
            try:
                sdk = await self._client_manager.get_sdk_client()
                self._ctx_mgr = self._client_manager.open_sdk_websocket(
                    sdk=sdk,
                    path="/speech-to-text-realtime/ws",
                    params=connect_kwargs,
                    socket_cls=AsyncSpeechToTextRealtimeStreamingSocketClient,
                    fallback_connect=sdk.speech_to_text_realtime_streaming.connect,
                )
                self._ws = await asyncio.wait_for(self._ctx_mgr.__aenter__(), timeout=connect_timeout)
                self._closed = False
                return self
            except (GeneratorExit, asyncio.CancelledError):
                self._ctx_mgr = None
                self._ws = None
                raise
            except Exception as exc:
                self._ctx_mgr = None
                self._ws = None
                mapped = map_sarvam_exception(exc, secret=secret)
                if not mapped.is_retryable or attempt >= retries:
                    if mapped is exc:
                        raise
                    raise mapped from exc
                delay = await self._client_manager.prepare_retry_delay(mapped, attempt)
                await asyncio.sleep(delay)

        raise SarvamStreamError("Unable to open Sarvam streaming STT session.")

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    def _require_open_socket(self) -> Any:
        if self._ws is None or self._closed:
            raise SarvamStreamError("Sarvam streaming STT session is not open.", is_retryable=False)
        return self._ws

    async def send_audio_chunk(self, audio_bytes: bytes) -> None:
        """Send an incremental PCM chunk (split automatically to stay within 16,000-byte frame limit)."""
        if not audio_bytes:
            return
        ws = self._require_open_socket()
        secret = self._client_manager.settings.get_sarvam_api_key()
        try:
            for offset in range(0, len(audio_bytes), _MAX_AUDIO_FRAME_BYTES):
                slice_bytes = audio_bytes[offset : offset + _MAX_AUDIO_FRAME_BYTES]
                encoded = base64.b64encode(slice_bytes).decode("ascii")
                await ws.send_realtime_audio_input(RealtimeAudioInput(audio=encoded))
        except (GeneratorExit, asyncio.CancelledError):
            raise
        except Exception as exc:
            mapped = map_sarvam_exception(exc, secret=secret)
            if mapped is exc:
                raise
            raise mapped from exc

    async def flush(self) -> None:
        """Flush buffered audio to finalize current utterance."""
        ws = self._require_open_socket()
        await ws.send_realtime_flush(RealtimeFlush())

    async def end_turn(self) -> None:
        """Signal speech end when using manual endpointing or after audio.end."""
        ws = self._require_open_socket()
        if self._config.endpointing == "manual":
            await ws.send_realtime_speech_end(RealtimeSpeechEnd())
        else:
            await ws.send_realtime_flush(RealtimeFlush())

    async def ping(self) -> None:
        """Keep the realtime WebSocket alive during pauses (<60s inactivity timeout)."""
        ws = self._require_open_socket()
        await ws.send_realtime_ping(RealtimePing())

    async def update_config(
        self,
        *,
        language_code: Optional[str] = None,
        mode: Optional[STTMode] = None,
        prompt: Optional[str] = None,
    ) -> None:
        """Update language, mode, or prompt on an active streaming session."""
        ws = self._require_open_socket()
        kwargs: Dict[str, Any] = {}
        if language_code is not None:
            kwargs["language_code"] = to_sarvam_stt_language_code(
                language_code, for_realtime_ws=True
            )
            self._config.language_code = canonicalize_language_code(language_code)
        if mode is not None:
            kwargs["mode"] = mode.value
            self._config.mode = mode
        if prompt is not None:
            kwargs["prompt"] = prompt
            self._config.prompt = prompt
        if kwargs:
            await ws.send_realtime_config_update(RealtimeConfigUpdate(**kwargs))

    async def receive_events(self) -> AsyncIterator[StreamingTranscriptEvent]:
        """Yield normalized transcript, VAD, and error events from Sarvam Realtime STT."""
        ws = self._require_open_socket()
        secret = self._client_manager.settings.get_sarvam_api_key()
        explicit_lang = (
            None
            if canonicalize_language_code(self._config.language_code) in ("auto", "unknown")
            else canonicalize_language_code(self._config.language_code)
        )

        try:
            async for raw_evt in ws:
                if isinstance(raw_evt, RealtimeSessionBegin):
                    yield StreamingTranscriptEvent(
                        event_type="session.begin",
                        request_id=raw_evt.request_id,
                    )
                elif isinstance(raw_evt, RealtimeVadSpeechStart):
                    yield StreamingTranscriptEvent(
                        event_type="vad.start",
                        utterance_idx=raw_evt.utterance_idx,
                    )
                elif isinstance(raw_evt, RealtimeVadSpeechEnd):
                    yield StreamingTranscriptEvent(
                        event_type="vad.end",
                        utterance_idx=raw_evt.utterance_idx,
                    )
                elif isinstance(raw_evt, RealtimeTranscriptPartial):
                    lang = (
                        canonicalize_language_code(raw_evt.language)
                        if raw_evt.language
                        else explicit_lang
                    )
                    yield StreamingTranscriptEvent(
                        event_type="transcript.partial",
                        text=raw_evt.text,
                        detected_language=lang,
                        utterance_idx=raw_evt.utterance_idx,
                        is_final=False,
                    )
                elif isinstance(raw_evt, RealtimeTranscriptFinal):
                    lang = (
                        canonicalize_language_code(raw_evt.language)
                        if raw_evt.language
                        else explicit_lang
                    )
                    yield StreamingTranscriptEvent(
                        event_type="transcript.final",
                        text=(raw_evt.text or "").strip(),
                        detected_language=lang,
                        language_confidence=raw_evt.language_confidence,
                        utterance_idx=raw_evt.utterance_idx,
                        is_final=True,
                        start_s=raw_evt.start_s,
                        end_s=raw_evt.end_s,
                    )
                elif isinstance(raw_evt, RealtimeConfigUpdated):
                    yield StreamingTranscriptEvent(event_type="config.updated")
                elif isinstance(raw_evt, RealtimeSessionEnd):
                    yield StreamingTranscriptEvent(
                        event_type="session.end",
                        request_id=raw_evt.request_id,
                    )
                    return
                elif isinstance(raw_evt, RealtimeError):
                    if raw_evt.is_fatal:
                        if raw_evt.status_code == 401 or raw_evt.code == "invalid_subscription_key":
                            raise SarvamAuthenticationError(raw_evt.message, status_code=401)
                        if raw_evt.status_code == 429:
                            raise SarvamRateLimitError(raw_evt.message, status_code=429)
                        raise SarvamStreamError(
                            raw_evt.message,
                            status_code=raw_evt.status_code,
                            error_code=raw_evt.code,
                            is_retryable=False,
                        )
                    yield StreamingTranscriptEvent(
                        event_type="error",
                        text=raw_evt.message,
                        error_code=raw_evt.code,
                        is_fatal=False,
                    )
        except (GeneratorExit, asyncio.CancelledError):
            raise
        except Exception as exc:
            mapped = map_sarvam_exception(exc, secret=secret)
            if mapped is exc:
                raise
            raise mapped from exc

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._ws is not None:
                try:
                    await self._ws.send_realtime_end(RealtimeEnd())
                except Exception:
                    pass
            if self._ctx_mgr is not None:
                await self._ctx_mgr.__aexit__(None, None, None)
        finally:
            self._ws = None
            self._ctx_mgr = None
