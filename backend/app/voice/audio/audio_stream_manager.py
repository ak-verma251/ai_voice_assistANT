"""Real-time audio streaming session manager with VAD, barge-in cancellation, and TTS streaming."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Sequence

from pydantic import BaseModel

from ..brain.conversation_manager import ConversationManager, ToolExecutor
from ..brain.llm_interface import ToolDefinition
from ..config import VoiceSettings, get_voice_settings
from ..memory.retention_manager import RetentionManager
from ..memory.session_store import SessionStore
from ..providers.base import (
    AudioStreamConfig,
    SpeechProviderInterface,
    StreamingSTTSession,
    STTMode,
    TTSAudioFormat,
)
from ..providers.regional_tts import RegionalTTSProvider
from ..providers.sarvam.exceptions import SarvamError
from ..schemas.events import (
    AssistantAudioChunkEvent,
    AssistantAudioCompleteEvent,
    AssistantErrorEvent,
    AssistantInterruptedEvent,
    AssistantTextEvent,
    AssistantThinkingEvent,
    AudioChunkEvent,
    AudioEndEvent,
    ConversationCancelEvent,
    LanguageChangeEvent,
    SessionClearEvent,
    SessionEndEvent,
    SessionReadyEvent,
    SessionStartEvent,
    TranscriptFinalEvent,
    TranscriptPartialEvent,
)
from ..services.language_manager import TTSStrategy
from ..tools.permission_manager import PermissionManager, SessionIdentity, VoiceAuthError
from .audio_capture_protocol import AudioCaptureSpec, AudioProtocolError
from .audio_chunk_manager import AudioChunkManager
from .audio_decoder import AudioDecoder, DecodedAudioFrame
from .audio_encoder import encode_b64, pcm16_to_wav_bytes
from .vad_manager import VADManager

logger = logging.getLogger(__name__)

SendEventFn = Callable[[BaseModel], Awaitable[None]]


def _strategy_to_tts_mode(strategy: TTSStrategy) -> str:
    if strategy == TTSStrategy.SARVAM_TTS:
        return "sarvam"
    if strategy == TTSStrategy.GATEWAY_FALLBACK:
        return "gateway_fallback"
    if strategy == TTSStrategy.NATIVE_FALLBACK:
        return "native_fallback"
    return "text_only"


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।॥۔؟])\s+")


def _has_speakable_content(text: str) -> bool:
    return any(ch.isalnum() for ch in (text or ""))


def _split_tts_segments(text: str, max_chars: int = 2200) -> List[str]:
    """Split long TTS text along sentence/word boundaries so Bulbul character limits are never exceeded."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    segments: List[str] = []
    current = ""
    for sentence in _SENTENCE_SPLIT_RE.split(cleaned):
        part = sentence.strip()
        if not part:
            continue
        if len(part) > max_chars:
            if current:
                segments.append(current)
                current = ""
            for i in range(0, len(part), max_chars):
                sub = part[i : i + max_chars].strip()
                if sub:
                    segments.append(sub)
            continue
        candidate = f"{current} {part}".strip() if current else part
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                segments.append(current)
            current = part
    if current:
        segments.append(current)
    return segments


class VoiceSessionHandler:
    """Manages a single live bidirectional WebSocket voice session."""

    def __init__(
        self,
        *,
        speech_provider: SpeechProviderInterface,
        conversation_manager: ConversationManager,
        send_event: SendEventFn,
        settings: Optional[VoiceSettings] = None,
        tools: Optional[Sequence[ToolDefinition]] = None,
        tool_executor: Optional[ToolExecutor] = None,
        permission_manager: Optional[PermissionManager] = None,
        session_store: Optional[SessionStore] = None,
        retention_manager: Optional[RetentionManager] = None,
        regional_tts: Optional[RegionalTTSProvider] = None,
        initial_auth_token: Optional[str] = None,
        user_id: Optional[str] = None,
        user_role: str = "GUEST",
        user_name: Optional[str] = None,
        seller_id: Optional[str] = None,
    ) -> None:
        self._settings = settings or get_voice_settings()
        self._speech = speech_provider
        self._brain = conversation_manager
        self._send_event = send_event
        self._send_lock = asyncio.Lock()

        self._tools = list(tools) if tools else []
        self._tool_executor = tool_executor
        self._permission_manager = permission_manager
        self._session_store = session_store or conversation_manager.session_store
        self._retention_manager = retention_manager
        self._regional_tts = regional_tts
        self._initial_auth_token = initial_auth_token
        self._user_id = user_id
        self._user_role = user_role
        self._roles: tuple[str, ...] = (user_role.upper(),)
        self._seller_id = seller_id
        self._authenticated = bool(user_id)
        self._user_name = user_name
        self._identity: Optional[SessionIdentity] = None

        self.session_id: str = f"hlv_{uuid.uuid4().hex[:16]}"
        self._resume_token: Optional[str] = None
        self._purge_on_close = False
        self._started = False
        self._closed = False

        self._capture_spec = AudioCaptureSpec(max_frame_bytes=self._settings.audio_max_frame_bytes)
        self._decoder = AudioDecoder(
            self._capture_spec, max_frame_bytes=self._settings.audio_max_frame_bytes
        )
        self._chunk_mgr = AudioChunkManager(
            max_queue_size=self._settings.audio_chunk_queue_size,
            max_turn_bytes=self._settings.audio_max_turn_bytes,
        )
        self._vad_mgr = VADManager(
            rms_speech_threshold=self._settings.vad_rms_speech_threshold,
            barge_in_consecutive_frames=self._settings.vad_barge_in_consecutive_frames,
        )

        self._stt_session: Optional[StreamingSTTSession] = None
        self._stt_recv_task: Optional[asyncio.Task[None]] = None
        self._stt_idle_task: Optional[asyncio.Task[None]] = None
        self._stt_open_lock = asyncio.Lock()
        self._last_stt_audio_ts: float = 0.0
        self._stt_idle_timeout_sec: float = 40.0
        self._streaming_final_event = asyncio.Event()
        self._awaiting_final_transcript = False
        self._awaiting_speech_after_eot = False
        self._current_turn_id: str = uuid.uuid4().hex[:12]

        self._response_task: Optional[asyncio.Task[None]] = None
        self._active_response_id: Optional[str] = None
        self._active_cancel_event: Optional[asyncio.Event] = None

        self._tts_codec = TTSAudioFormat.MP3
        self._tts_sample_rate = 22050
        self._preferred_speaker: Optional[str] = None
        self._native_fallback_enabled = True
        self._page_context: Optional[Dict[str, Any]] = None

    @property
    def active_response_id(self) -> Optional[str]:
        return self._active_response_id

    @property
    def is_assistant_speaking(self) -> bool:
        return (
            self._active_response_id is not None
            and self._response_task is not None
            and not self._response_task.done()
        )

    async def _emit(self, event: BaseModel) -> None:
        if self._closed:
            return
        async with self._send_lock:
            if not self._closed:
                await self._send_event(event)

    async def handle_session_start(self, event: SessionStartEvent) -> bool:
        """Authenticate caller, bind or resume an owner-isolated session, and emit session.ready."""
        if self._permission_manager is not None:
            token = event.auth_token or self._initial_auth_token
            try:
                identity = self._permission_manager.authenticate_token(token)
            except VoiceAuthError as exc:
                await self._emit(
                    AssistantErrorEvent(
                        session_id=self.session_id,
                        code=exc.code,
                        message=exc.message,
                        recoverable=False,
                    )
                )
                return False
        else:
            identity = self._identity or SessionIdentity(
                authenticated=self._authenticated,
                user_id=self._user_id,
                display_name=self._user_name,
                role=self._user_role,
                roles=self._roles,
                seller_id=self._seller_id,
                session_id=self.session_id,
            )

        try:
            session_record, issued_resume_token = self._session_store.bind_or_resume_session(
                identity=identity,
                requested_session_id=event.resume_session_id,
                resume_token=event.resume_token,
                default_session_id=self.session_id,
            )
        except VoiceAuthError as exc:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=False,
                )
            )
            return False

        self.session_id = session_record.session_id
        if issued_resume_token is not None:
            self._resume_token = issued_resume_token
        bound_identity = session_record.identity
        self._identity = bound_identity
        self._authenticated = bound_identity.authenticated
        self._user_id = bound_identity.user_id
        self._user_role = bound_identity.role
        self._roles = bound_identity.roles
        self._seller_id = bound_identity.seller_id
        if bound_identity.display_name:
            self._user_name = bound_identity.display_name

        self._capture_spec = AudioCaptureSpec(
            sample_rate=event.sample_rate,
            encoding=event.encoding,
            binary_framing=event.binary_framing,
            max_frame_bytes=self._settings.audio_max_frame_bytes,
        )
        self._decoder.update_spec(self._capture_spec)

        self._tts_codec = TTSAudioFormat(event.tts_codec)
        self._tts_sample_rate = event.tts_sample_rate
        self._preferred_speaker = event.speaker
        self._native_fallback_enabled = event.native_fallback_enabled
        self._page_context = event.page_context

        lang_state = self._brain.get_or_create_language_state(
            self.session_id,
            preferred_language=event.preferred_language,
            preferred_speaker=event.speaker,
        )
        lang_state.native_fallback_enabled = event.native_fallback_enabled

        active_lang = (
            lang_state.preferred_language
            if lang_state.preferred_language != "auto"
            else lang_state.active_response_language
        )
        tts_plan = self._brain.language_manager.resolve_tts_plan(
            active_lang,
            preferred_speaker=lang_state.preferred_speaker,
            native_fallback_enabled=self._native_fallback_enabled,
        )
        self._started = True

        await self._emit(
            SessionReadyEvent(
                session_id=self.session_id,
                resume_token=self._resume_token if issued_resume_token is not None else None,
                user_role=self._user_role,
                active_language=lang_state.preferred_language,
                tts_mode=_strategy_to_tts_mode(tts_plan.strategy),  # type: ignore[arg-type]
                sarvam_tts_supported=tts_plan.sarvam_tts_supported,
                native_voice_candidates=tts_plan.native_voice_candidates,
                audio_protocol={
                    "binary_framing": self._capture_spec.binary_framing,
                    "sample_rate": self._capture_spec.sample_rate,
                    "encoding": self._capture_spec.encoding,
                    "channels": 1,
                    "expected_chunk_bytes": self._capture_spec.expected_chunk_bytes(),
                },
                capabilities={
                    "stt_model": self._settings.sarvam_stt_model,
                    "tts_model": self._settings.sarvam_tts_model,
                    "barge_in_supported": True,
                    "authenticated": self._authenticated,
                    "tools_enabled": bool(self._tools),
                    "raw_audio_persisted": self._settings.memory_persist_raw_audio,
                    "session_ttl_sec": self._settings.memory_session_ttl_sec,
                },
            )
        )
        return True

    async def handle_binary_frame(self, raw_bytes: bytes) -> None:
        """Process an uplink WebSocket binary audio frame."""
        if not self._started:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code="session_not_started",
                    message="Send `session.start` before streaming binary audio.",
                    recoverable=True,
                )
            )
            return
        try:
            frame = self._decoder.decode_binary_frame(raw_bytes)
        except AudioProtocolError as exc:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=True,
                )
            )
            return
        await self._process_decoded_frame(frame)

    async def handle_audio_chunk_event(self, event: AudioChunkEvent) -> None:
        """Process a JSON base64 `audio.chunk` fallback event."""
        if not self._started:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code="session_not_started",
                    message="Send `session.start` before sending audio.chunk.",
                    recoverable=True,
                )
            )
            return
        try:
            frame = self._decoder.decode_json_chunk(event)
        except AudioProtocolError as exc:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code=exc.code,
                    message=exc.message,
                    recoverable=True,
                )
            )
            return
        await self._process_decoded_frame(frame)

    async def _process_decoded_frame(self, frame: DecodedAudioFrame) -> None:
        vad_decision = self._vad_mgr.process_frame(
            frame.pcm_bytes,
            duration_ms=frame.duration_ms,
            assistant_is_speaking=self.is_assistant_speaking,
        )
        if vad_decision.barge_in_triggered:
            await self.cancel_active_response(reason="barge_in")

        if self._awaiting_speech_after_eot:
            if not vad_decision.is_speech_frame:
                # Ignore trailing silence after automatic EOT until speech resumes or audio.end arrives
                return
            self._awaiting_speech_after_eot = False

        if not self._awaiting_final_transcript:
            self._awaiting_final_transcript = True
            self._streaming_final_event.clear()

        self._chunk_mgr.append_chunk(frame.pcm_bytes)
        await self._forward_chunk_to_stt(frame.pcm_bytes)

        if vad_decision.silence_eot_triggered and not self._streaming_final_event.is_set():
            await self._finalize_turn(turn_id=self._current_turn_id, auto_eot=True)

    async def _ensure_stt_stream(self) -> Optional[StreamingSTTSession]:
        async with self._stt_open_lock:
            if self._closed:
                return None
            if self._stt_session is not None:
                return self._stt_session

            lang_state = self._brain.get_or_create_language_state(self.session_id)
            stt_mode = self._brain.language_manager.select_stt_mode(
                language_code=lang_state.preferred_language,
                prefer_codemix=lang_state.prefer_codemix_stt,
            )
            cfg = AudioStreamConfig(
                language_code=lang_state.preferred_language,
                mode=stt_mode,
                sample_rate=self._capture_spec.sample_rate,
                encoding="linear16",
                stream_type=self._settings.sarvam_stt_stream_type,
            )
            session = self._speech.start_streaming_transcription(cfg)
            try:
                await session.__aenter__()
                self._stt_session = session
                self._streaming_final_event.clear()
                self._last_stt_audio_ts = time.monotonic()
                self._stt_recv_task = asyncio.create_task(self._stt_receiver_loop(session))
                self._stt_idle_task = asyncio.create_task(self._stt_idle_watchdog(session))
                return session
            except Exception as exc:
                logger.warning("Streaming STT connection failed; falling back to turn buffer: %s", exc)
                self._stt_session = None
                return None

    async def _stt_idle_watchdog(self, stt_session: StreamingSTTSession) -> None:
        """Close idle streaming STT WebSockets before Sarvam's 60s inactivity cutoff fires."""
        try:
            while not self._closed and self._stt_session is stt_session:
                elapsed = time.monotonic() - self._last_stt_audio_ts
                remaining = self._stt_idle_timeout_sec - elapsed
                if remaining <= 0:
                    if not self._awaiting_final_transcript:
                        logger.debug(
                            "Closing idle STT stream cleanly in session=%s after %.1fs inactivity.",
                            self.session_id,
                            elapsed,
                        )
                        if self._stt_session is stt_session:
                            self._stt_session = None
                        recv_task = self._stt_recv_task
                        self._stt_recv_task = None
                        self._stt_idle_task = None
                        if recv_task is not None and not recv_task.done():
                            recv_task.cancel()
                        try:
                            await stt_session.aclose()
                        except Exception:
                            pass
                        return
                    if hasattr(stt_session, "ping"):
                        try:
                            await stt_session.ping()
                            self._last_stt_audio_ts = time.monotonic()
                        except Exception:
                            return
                    remaining = self._stt_idle_timeout_sec
                await asyncio.sleep(min(remaining, 10.0))
        except asyncio.CancelledError:
            return

    async def _forward_chunk_to_stt(self, pcm_bytes: bytes) -> None:
        session = await self._ensure_stt_stream()
        if session is None:
            return
        try:
            await session.send_audio_chunk(pcm_bytes)
            self._last_stt_audio_ts = time.monotonic()
        except Exception as exc:
            logger.warning("Failed sending chunk to streaming STT (will use REST fallback): %s", exc)
            await self._close_stt_stream()

    async def _stt_receiver_loop(self, stt_session: StreamingSTTSession) -> None:
        try:
            async for evt in stt_session.receive_events():
                if self._closed:
                    return
                if evt.event_type == "vad.start":
                    self._vad_mgr.notify_server_vad_start()
                    if self.is_assistant_speaking:
                        await self.cancel_active_response(reason="barge_in")
                elif evt.event_type == "vad.end":
                    self._vad_mgr.notify_server_vad_end()
                elif evt.event_type == "transcript.partial" and evt.text:
                    await self._emit(
                        TranscriptPartialEvent(
                            session_id=self.session_id,
                            turn_id=self._current_turn_id,
                            text=evt.text,
                            detected_language=evt.detected_language,
                        )
                    )
                elif evt.event_type == "transcript.final":
                    if not self._awaiting_final_transcript:
                        # Ignore duplicate/late streaming final if REST fallback already handled this turn
                        continue
                    self._awaiting_final_transcript = False
                    self._awaiting_speech_after_eot = True
                    self._streaming_final_event.set()
                    turn_id = self._current_turn_id
                    self._current_turn_id = uuid.uuid4().hex[:12]
                    self._chunk_mgr.clear_turn()
                    self._vad_mgr.reset_turn()

                    text = (evt.text or "").strip()
                    if text:
                        await self._emit(
                            TranscriptFinalEvent(
                                session_id=self.session_id,
                                turn_id=turn_id,
                                text=text,
                                detected_language=evt.detected_language,
                                confidence=evt.language_confidence,
                            )
                        )
                        await self._start_response_pipeline(
                            user_text=text,
                            detected_language=evt.detected_language,
                            confidence=evt.language_confidence,
                        )
                    else:
                        await self._emit(
                            AssistantErrorEvent(
                                session_id=self.session_id,
                                code="empty_transcript",
                                message="I didn't catch that clearly. Please speak again.",
                                recoverable=True,
                            )
                        )
                elif evt.event_type == "error":
                    await self._emit(
                        AssistantErrorEvent(
                            session_id=self.session_id,
                            code=evt.error_code or "stt_warning",
                            message=evt.text or "Speech recognition warning.",
                            recoverable=True,
                        )
                    )
        except asyncio.CancelledError:
            raise
        except SarvamError as exc:
            low_msg = (exc.message or "").lower()
            if "no audio received" in low_msg:
                # Benign Sarvam 60s inactivity disconnect: stream reopens transparently on next speech.
                logger.info("Sarvam STT idle stream closed in session=%s; will reopen on next turn.", self.session_id)
                self._awaiting_final_transcript = False
            else:
                logger.warning("Sarvam STT stream error in session=%s: %s", self.session_id, exc.message)
                await self._emit(
                    AssistantErrorEvent(
                        session_id=self.session_id,
                        code=exc.error_code,
                        message=exc.message,
                        recoverable=True,
                    )
                )
        except Exception as exc:
            logger.warning("Unexpected STT receiver error in session=%s: %s", self.session_id, exc)
        finally:
            if self._stt_session is stt_session:
                self._stt_session = None
            idle_task = self._stt_idle_task
            if idle_task is not None and not idle_task.done():
                self._stt_idle_task = None
                idle_task.cancel()

    async def handle_audio_end(self, event: AudioEndEvent) -> None:
        """Finalize current speech turn and trigger reasoning + TTS if streaming hasn't finalized."""
        self._awaiting_speech_after_eot = False
        if not self._awaiting_final_transcript and self._chunk_mgr.buffered_bytes == 0:
            # Turn was already finalized by server VAD or automatic local EOT
            return

        await self._finalize_turn(
            turn_id=event.turn_id or self._current_turn_id,
            auto_eot=False,
        )

    async def _finalize_turn(self, *, turn_id: str, auto_eot: bool) -> None:
        if not self._awaiting_final_transcript and self._chunk_mgr.buffered_bytes == 0:
            self._awaiting_speech_after_eot = auto_eot
            return

        if self._stt_session is not None and not self._streaming_final_event.is_set():
            try:
                await self._stt_session.end_turn()
                await asyncio.wait_for(self._streaming_final_event.wait(), timeout=4.0)
                self._awaiting_final_transcript = False
                self._awaiting_speech_after_eot = auto_eot
                self._streaming_final_event.clear()
                return
            except (asyncio.TimeoutError, Exception):
                pass

        if self._streaming_final_event.is_set():
            self._awaiting_final_transcript = False
            self._awaiting_speech_after_eot = auto_eot
            self._streaming_final_event.clear()
            return

        # REST STT fallback on bounded current-turn PCM buffer; close old STT stream to prevent late duplicate finals
        self._awaiting_final_transcript = False
        self._awaiting_speech_after_eot = auto_eot
        await self._close_stt_stream()
        pcm_bytes = self._chunk_mgr.get_turn_pcm_and_clear()
        self._vad_mgr.reset_turn()
        min_audio_bytes = int(self._capture_spec.sample_rate * 0.05 * 2)
        if len(pcm_bytes) < min_audio_bytes:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code="empty_transcript",
                    message="No speech detected. Please try speaking again.",
                    recoverable=True,
                )
            )
            return

        wav_bytes = pcm16_to_wav_bytes(pcm_bytes, sample_rate=self._capture_spec.sample_rate)
        lang_state = self._brain.get_or_create_language_state(self.session_id)
        stt_mode = self._brain.language_manager.select_stt_mode(
            language_code=lang_state.preferred_language,
            prefer_codemix=lang_state.prefer_codemix_stt,
        )

        try:
            transcript = await self._speech.transcribe(
                wav_bytes,
                language_code=lang_state.preferred_language,
                mode=stt_mode,
                filename="turn.wav",
            )
        except SarvamError as exc:
            logger.warning("STT fallback failed in session=%s: %s", self.session_id, exc.message)
            ui_message = (
                "Temporary internet or DNS connection issue while processing speech. Please check your network and speak again."
                if exc.error_code in {"sarvam_network_error", "sarvam_timeout"}
                else exc.message
            )
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code=exc.error_code,
                    message=ui_message,
                    recoverable=True,
                )
            )
            return

        cleaned = (transcript.text or "").strip()
        if not cleaned:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code="empty_transcript",
                    message="I didn't catch that clearly. Please speak again.",
                    recoverable=True,
                )
            )
            return

        self._current_turn_id = uuid.uuid4().hex[:12]
        await self._emit(
            TranscriptFinalEvent(
                session_id=self.session_id,
                turn_id=turn_id,
                text=cleaned,
                detected_language=transcript.detected_language,
                confidence=transcript.language_confidence,
            )
        )
        await self._start_response_pipeline(
            user_text=cleaned,
            detected_language=transcript.detected_language,
            confidence=transcript.language_confidence,
        )

    async def _start_response_pipeline(
        self,
        *,
        user_text: str,
        detected_language: Optional[str],
        confidence: Optional[float],
    ) -> None:
        # Cancel any prior response before launching a new one
        if self.is_assistant_speaking:
            await self.cancel_active_response(reason="superseded")

        response_id = f"resp_{uuid.uuid4().hex[:12]}"
        cancel_event = asyncio.Event()
        self._active_response_id = response_id
        self._active_cancel_event = cancel_event
        self._response_task = asyncio.create_task(
            self._run_response_pipeline(
                response_id=response_id,
                cancel_event=cancel_event,
                user_text=user_text,
                detected_language=detected_language,
                confidence=confidence,
            )
        )

    def _is_response_valid(self, response_id: str, cancel_event: asyncio.Event) -> bool:
        return (
            not self._closed
            and not cancel_event.is_set()
            and self._active_response_id == response_id
        )

    async def _run_response_pipeline(
        self,
        *,
        response_id: str,
        cancel_event: asyncio.Event,
        user_text: str,
        detected_language: Optional[str],
        confidence: Optional[float],
    ) -> None:
        t_start = time.perf_counter()
        tts_mode: str = "text_only"
        total_chunks = 0
        tts_err_code: Optional[str] = None
        tts_err_msg: Optional[str] = None
        tts_queue: asyncio.Queue[Optional[str]] = asyncio.Queue()
        tts_worker_task: Optional[asyncio.Task[None]] = None
        pipeline_active = False
        queued_any_tts = False

        try:
            if not self._is_response_valid(response_id, cancel_event):
                return

            await self._emit(
                AssistantThinkingEvent(
                    session_id=self.session_id,
                    response_id=response_id,
                    stage="reasoning",
                )
            )

            lang_res = None
            speech_text = ""
            display_text = ""
            requires_confirmation = False

            async def _stream_encoded_chunks(
                byte_iter: AsyncIterator[bytes],
                *,
                codec: TTSAudioFormat,
                sample_rate: int,
            ) -> None:
                nonlocal total_chunks
                is_pcm16 = codec == TTSAudioFormat.LINEAR16
                pcm_pending = b""
                async for raw_bytes in byte_iter:
                    if not self._is_response_valid(response_id, cancel_event):
                        return
                    if not raw_bytes:
                        continue
                    payload = pcm_pending + raw_bytes if is_pcm16 else raw_bytes
                    if is_pcm16:
                        even_len = len(payload) - (len(payload) % 2)
                        pcm_pending = payload[even_len:]
                        payload = payload[:even_len]
                    if not payload:
                        continue
                    await self._emit(
                        AssistantAudioChunkEvent(
                            session_id=self.session_id,
                            response_id=response_id,
                            seq=total_chunks,
                            codec=codec.value,
                            sample_rate=sample_rate,
                            audio_b64=encode_b64(payload),
                        )
                    )
                    total_chunks += 1

            async def _run_segment_tts(segment: str, *, active_lang_res: Any) -> None:
                nonlocal tts_err_code, tts_err_msg
                seg_strategy = active_lang_res.tts_plan.strategy
                if seg_strategy == TTSStrategy.SARVAM_TTS:
                    await _stream_encoded_chunks(
                        self._speech.synthesize_stream(
                            segment,
                            language_code=active_lang_res.response_language,
                            speaker=active_lang_res.tts_plan.sarvam_speaker,
                            audio_format=self._tts_codec,
                            sample_rate=self._tts_sample_rate,
                        ),
                        codec=self._tts_codec,
                        sample_rate=self._tts_sample_rate,
                    )
                elif self._regional_tts is not None and self._regional_tts.is_available(active_lang_res.response_language):
                    reg_fmt, reg_sr, _reg_voice, reg_iter = await self._regional_tts.synthesize_stream(
                        segment,
                        language_code=active_lang_res.response_language,
                        speaker=self._preferred_speaker,
                    )
                    await _stream_encoded_chunks(reg_iter, codec=reg_fmt, sample_rate=reg_sr)
                else:
                    tts_err_code = "regional_tts_unavailable"
                    tts_err_msg = f"Regional TTS unavailable for {active_lang_res.response_language}."

            async def _pipelined_tts_worker(active_lang_res: Any) -> None:
                nonlocal tts_err_code, tts_err_msg
                sent_synth_event = False
                while True:
                    seg = await tts_queue.get()
                    try:
                        if seg is None or not self._is_response_valid(response_id, cancel_event):
                            return
                        if not _has_speakable_content(seg) or tts_err_msg is not None:
                            continue
                        if not sent_synth_event:
                            sent_synth_event = True
                            await self._emit(
                                AssistantThinkingEvent(
                                    session_id=self.session_id,
                                    response_id=response_id,
                                    stage="synthesizing",
                                )
                            )
                        try:
                            await _run_segment_tts(seg, active_lang_res=active_lang_res)
                        except SarvamError as exc:
                            tts_err_code, tts_err_msg = exc.error_code, exc.message
                        except Exception as reg_exc:
                            tts_err_code = "regional_tts_error"
                            tts_err_msg = f"Regional TTS fallback error: {reg_exc}"
                    finally:
                        tts_queue.task_done()

            async for evt in self._brain.process_turn_stream(
                session_id=self.session_id,
                user_text=user_text,
                stt_detected_language=detected_language,
                stt_confidence=confidence,
                user_role=self._user_role,
                user_name=self._user_name,
                session_auth_context={
                    "identity": self._identity.model_dump() if self._identity else None,
                    "user_id": self._user_id,
                    "user_role": self._user_role,
                    "roles": list(self._roles),
                    "seller_id": self._seller_id,
                    "authenticated": self._authenticated,
                    "user_name": self._user_name,
                    "session_id": self.session_id,
                },
                page_context=self._page_context,
                tools=self._tools or None,
                tool_executor=self._tool_executor,
                cancel_event=cancel_event,
            ):
                if not self._is_response_valid(response_id, cancel_event):
                    return

                if evt.event_type == "language_resolved":
                    lang_res = evt.language_resolution
                    if lang_res is not None:
                        tts_mode = _strategy_to_tts_mode(lang_res.tts_plan.strategy)
                        strat = lang_res.tts_plan.strategy
                        resp_lang = lang_res.response_language
                        can_pipeline = (
                            strat == TTSStrategy.GATEWAY_FALLBACK
                            and self._regional_tts is not None
                            and self._regional_tts.is_available(resp_lang)
                            and resp_lang != "ur-IN"
                        ) or (
                            strat == TTSStrategy.SARVAM_TTS
                            and self._tts_codec == TTSAudioFormat.LINEAR16
                        )
                        if can_pipeline and tts_worker_task is None:
                            pipeline_active = True
                            tts_worker_task = asyncio.create_task(_pipelined_tts_worker(lang_res))
                elif evt.event_type == "tool_call" and evt.tool_call is not None:
                    await self._emit(
                        AssistantThinkingEvent(
                            session_id=self.session_id,
                            response_id=response_id,
                            stage="tool_call",
                            tool_name=evt.tool_call.name,
                        )
                    )
                elif evt.event_type == "text_delta" and lang_res is not None:
                    await self._emit(
                        AssistantTextEvent(
                            session_id=self.session_id,
                            response_id=response_id,
                            delta=evt.text,
                            full_text="",
                            is_final=False,
                            language_code=lang_res.response_language,
                            tts_mode=tts_mode,  # type: ignore[arg-type]
                            native_voice_candidates=lang_res.tts_plan.native_voice_candidates,
                        )
                    )
                elif evt.event_type == "speakable_chunk" and pipeline_active:
                    if _has_speakable_content(evt.text):
                        queued_any_tts = True
                        tts_queue.put_nowait(evt.text)
                elif evt.event_type == "cancelled":
                    return
                elif evt.event_type == "done":
                    display_text = evt.display_text
                    speech_text = evt.speech_text
                    requires_confirmation = evt.requires_confirmation
                    lang_res = evt.language_resolution

            if not self._is_response_valid(response_id, cancel_event) or lang_res is None:
                return

            await self._emit(
                AssistantTextEvent(
                    session_id=self.session_id,
                    response_id=response_id,
                    delta="",
                    full_text=display_text,
                    is_final=True,
                    language_code=lang_res.response_language,
                    tts_mode=tts_mode,  # type: ignore[arg-type]
                    native_voice_candidates=lang_res.tts_plan.native_voice_candidates,
                    requires_confirmation=requires_confirmation,
                )
            )

            async def _maybe_run_sarvam_rest_fallback() -> None:
                nonlocal tts_err_code, tts_err_msg
                if not (
                    strategy == TTSStrategy.SARVAM_TTS
                    and total_chunks == 0
                    and _has_speakable_content(speech_text)
                    and self._is_response_valid(response_id, cancel_event)
                ):
                    return
                try:
                    rest_res = await self._speech.synthesize(
                        speech_text[:2400],
                        language_code=lang_res.response_language,
                        speaker=lang_res.tts_plan.sarvam_speaker,
                        audio_format=self._tts_codec,
                        sample_rate=self._tts_sample_rate,
                    )
                    if not self._is_response_valid(response_id, cancel_event):
                        return
                    raw_audio = rest_res.audio_bytes or b""

                    async def _rest_slices() -> AsyncIterator[bytes]:
                        for off in range(0, len(raw_audio), 4096):
                            yield raw_audio[off : off + 4096]

                    await _stream_encoded_chunks(
                        _rest_slices(),
                        codec=self._tts_codec,
                        sample_rate=self._tts_sample_rate,
                    )
                    tts_err_code, tts_err_msg = None, None
                except (SarvamError, Exception) as rest_exc:
                    if tts_err_msg is None:
                        logger.warning("REST TTS fallback also failed: %s", rest_exc)

            strategy = lang_res.tts_plan.strategy
            if pipeline_active and tts_worker_task is not None:
                if not queued_any_tts and _has_speakable_content(speech_text):
                    tts_queue.put_nowait(speech_text)
                tts_queue.put_nowait(None)
                await tts_worker_task
                await _maybe_run_sarvam_rest_fallback()
            elif strategy in (TTSStrategy.SARVAM_TTS, TTSStrategy.GATEWAY_FALLBACK) and _has_speakable_content(speech_text):
                await self._emit(
                    AssistantThinkingEvent(
                        session_id=self.session_id,
                        response_id=response_id,
                        stage="synthesizing",
                    )
                )
                if strategy == TTSStrategy.SARVAM_TTS:
                    is_pcm16 = self._tts_codec == TTSAudioFormat.LINEAR16
                    segments = (
                        _split_tts_segments(speech_text, max_chars=2200)
                        if is_pcm16
                        else _split_tts_segments(speech_text, max_chars=3400)[:1]
                    )
                    try:
                        for seg in segments:
                            if not self._is_response_valid(response_id, cancel_event):
                                return
                            await _run_segment_tts(seg, active_lang_res=lang_res)
                    except SarvamError as exc:
                        tts_err_code, tts_err_msg = exc.error_code, exc.message
                    await _maybe_run_sarvam_rest_fallback()
                elif self._regional_tts is not None and self._regional_tts.is_available(lang_res.response_language):
                    try:
                        await _run_segment_tts(speech_text, active_lang_res=lang_res)
                    except Exception as reg_exc:
                        tts_err_code = "regional_tts_error"
                        tts_err_msg = f"Regional TTS fallback error: {reg_exc}"
                else:
                    tts_err_code = "regional_tts_unavailable"
                    tts_err_msg = f"Regional TTS unavailable for {lang_res.response_language}."

            if strategy in (TTSStrategy.SARVAM_TTS, TTSStrategy.GATEWAY_FALLBACK):
                if not _has_speakable_content(speech_text):
                    tts_mode = "text_only"
                elif total_chunks == 0 and (tts_err_msg is not None or lang_res.tts_plan.native_fallback_enabled):
                    if tts_err_msg is not None:
                        logger.warning(
                            "Gateway TTS failed; degrading gracefully to native fallback: %s",
                            tts_err_msg,
                        )
                    tts_mode = (
                        "native_fallback"
                        if lang_res.tts_plan.native_fallback_enabled
                        else "text_only"
                    )
                    if tts_err_msg is not None:
                        await self._emit(
                            AssistantErrorEvent(
                                session_id=self.session_id,
                                response_id=response_id,
                                code=tts_err_code or "tts_error",
                                message=tts_err_msg,
                                recoverable=True,
                            )
                        )
                elif total_chunks == 0:
                    tts_mode = "text_only"

            if not self._is_response_valid(response_id, cancel_event):
                return

            elapsed_ms = int((time.perf_counter() - t_start) * 1000)
            await self._emit(
                AssistantAudioCompleteEvent(
                    session_id=self.session_id,
                    response_id=response_id,
                    total_chunks=total_chunks,
                    tts_mode=tts_mode,  # type: ignore[arg-type]
                    latency_ms=elapsed_ms,
                )
            )
        except asyncio.CancelledError:
            return
        finally:
            if tts_worker_task is not None and not tts_worker_task.done():
                tts_worker_task.cancel()
                try:
                    await tts_worker_task
                except (asyncio.CancelledError, Exception):
                    pass
            if self._active_response_id == response_id:
                self._active_response_id = None
                self._active_cancel_event = None

    async def cancel_active_response(self, *, reason: str = "user_cancel") -> None:
        """Immediately stop ongoing LLM/TTS generation and invalidate stale audio chunks."""
        cancelled_id = self._active_response_id
        cancel_evt = self._active_cancel_event
        task = self._response_task

        self._active_response_id = None
        self._active_cancel_event = None
        if cancel_evt is not None:
            cancel_evt.set()
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._response_task = None
        self._awaiting_speech_after_eot = False

        if cancelled_id is not None:
            await self._emit(
                AssistantInterruptedEvent(
                    session_id=self.session_id,
                    response_id=cancelled_id,
                    reason=reason,
                )
            )

    async def handle_conversation_cancel(self, event: ConversationCancelEvent) -> None:
        if (
            event.response_id
            and self._active_response_id
            and event.response_id != self._active_response_id
        ):
            return
        await self.cancel_active_response(reason=event.reason)

    async def handle_language_change(self, event: LanguageChangeEvent) -> None:
        """Switch session response language and update open STT stream without resetting context."""
        try:
            state = self._brain.switch_session_language(
                self.session_id,
                event.preferred_language,
                preferred_speaker=event.speaker,
            )
        except ValueError as exc:
            await self._emit(
                AssistantErrorEvent(
                    session_id=self.session_id,
                    code="unsupported_language",
                    message=str(exc),
                    recoverable=True,
                )
            )
            return

        if event.speaker is not None:
            self._preferred_speaker = event.speaker

        if self._stt_session is not None:
            try:
                stt_mode = self._brain.language_manager.select_stt_mode(
                    language_code=state.preferred_language,
                    prefer_codemix=state.prefer_codemix_stt,
                )
                await self._stt_session.update_config(
                    language_code=state.preferred_language,
                    mode=stt_mode,
                )
            except Exception as exc:
                logger.warning("Could not update active STT stream language; will apply next turn: %s", exc)

        active_lang = (
            state.preferred_language
            if state.preferred_language != "auto"
            else state.active_response_language
        )
        tts_plan = self._brain.language_manager.resolve_tts_plan(
            active_lang,
            preferred_speaker=state.preferred_speaker,
            native_fallback_enabled=self._native_fallback_enabled,
        )
        await self._emit(
            SessionReadyEvent(
                session_id=self.session_id,
                user_role=self._user_role,
                active_language=state.preferred_language,
                tts_mode=_strategy_to_tts_mode(tts_plan.strategy),  # type: ignore[arg-type]
                sarvam_tts_supported=tts_plan.sarvam_tts_supported,
                native_voice_candidates=tts_plan.native_voice_candidates,
                audio_protocol={
                    "binary_framing": self._capture_spec.binary_framing,
                    "sample_rate": self._capture_spec.sample_rate,
                    "encoding": self._capture_spec.encoding,
                    "channels": 1,
                },
            )
        )

    async def handle_session_clear(self, event: SessionClearEvent) -> None:
        """Purge current conversation memory and rotate cleanly to a fresh session_id."""
        old_id = self.session_id
        prev_lang = self._brain.get_or_create_language_state(old_id).preferred_language
        prev_speaker = self._preferred_speaker

        await self.cancel_active_response(reason=event.reason)
        await self._close_stt_stream()
        self._chunk_mgr.clear_turn()
        self._vad_mgr.reset_turn()
        self._awaiting_speech_after_eot = False
        self._awaiting_final_transcript = False

        if self._retention_manager is not None:
            await self._retention_manager.purge_session(
                old_id,
                reason=event.reason,
                close_stream=False,
            )
        else:
            self._brain.clear_session(old_id)
            if self._permission_manager is not None:
                self._permission_manager.clear_session(old_id)

        new_record, new_resume_token = self._session_store.create_session(
            identity=self._identity,
        )
        self.session_id = new_record.session_id
        self._resume_token = new_resume_token
        self._identity = new_record.identity

        lang_state = self._brain.get_or_create_language_state(
            self.session_id,
            preferred_language=prev_lang,
            preferred_speaker=prev_speaker,
        )
        lang_state.native_fallback_enabled = self._native_fallback_enabled
        active_lang = (
            lang_state.preferred_language
            if lang_state.preferred_language != "auto"
            else lang_state.active_response_language
        )
        tts_plan = self._brain.language_manager.resolve_tts_plan(
            active_lang,
            preferred_speaker=prev_speaker,
            native_fallback_enabled=self._native_fallback_enabled,
        )
        await self._emit(
            SessionReadyEvent(
                session_id=self.session_id,
                resume_token=new_resume_token,
                user_role=self._user_role,
                active_language=lang_state.preferred_language,
                tts_mode=_strategy_to_tts_mode(tts_plan.strategy),  # type: ignore[arg-type]
                sarvam_tts_supported=tts_plan.sarvam_tts_supported,
                native_voice_candidates=tts_plan.native_voice_candidates,
                audio_protocol={
                    "binary_framing": self._capture_spec.binary_framing,
                    "sample_rate": self._capture_spec.sample_rate,
                    "encoding": self._capture_spec.encoding,
                    "channels": 1,
                    "expected_chunk_bytes": self._capture_spec.expected_chunk_bytes(),
                },
                capabilities={
                    "stt_model": self._settings.sarvam_stt_model,
                    "tts_model": self._settings.sarvam_tts_model,
                    "barge_in_supported": True,
                    "authenticated": self._authenticated,
                    "tools_enabled": bool(self._tools),
                    "raw_audio_persisted": self._settings.memory_persist_raw_audio,
                    "session_ttl_sec": self._settings.memory_session_ttl_sec,
                },
            )
        )

    async def handle_session_end(self, _event: SessionEndEvent) -> None:
        self._purge_on_close = True
        await self.aclose(purge_memory=True)

    async def _close_stt_stream(self) -> None:
        idle_task = self._stt_idle_task
        task = self._stt_recv_task
        session = self._stt_session
        self._stt_idle_task = None
        self._stt_recv_task = None
        self._stt_session = None

        for bg_task in (idle_task, task):
            if bg_task is not None and not bg_task.done():
                bg_task.cancel()
                try:
                    await bg_task
                except (asyncio.CancelledError, Exception):
                    pass
        if session is not None:
            try:
                await session.aclose()
            except Exception:
                pass

    async def aclose(self, *, purge_memory: Optional[bool] = None) -> None:
        """Terminate tasks, close STT stream, and purge ephemeral audio buffers (plus memory if ending)."""
        if self._closed:
            return
        self._closed = True
        await self.cancel_active_response(reason="session_end")
        await self._close_stt_stream()
        self._chunk_mgr.clear_turn()

        should_purge = purge_memory if purge_memory is not None else self._purge_on_close
        if should_purge:
            if self._retention_manager is not None:
                await self._retention_manager.purge_session(
                    self.session_id,
                    reason="session_end",
                    close_stream=False,
                )
            else:
                self._brain.clear_session(self.session_id)
                if self._permission_manager is not None:
                    self._permission_manager.clear_session(self.session_id)


class AudioStreamManager:
    """Registry managing active voice WebSocket sessions across the gateway."""

    def __init__(
        self,
        *,
        speech_provider: SpeechProviderInterface,
        conversation_manager: ConversationManager,
        settings: Optional[VoiceSettings] = None,
        tools: Optional[Sequence[ToolDefinition]] = None,
        tool_executor: Optional[ToolExecutor] = None,
        permission_manager: Optional[PermissionManager] = None,
        session_store: Optional[SessionStore] = None,
        retention_manager: Optional[RetentionManager] = None,
        regional_tts: Optional[RegionalTTSProvider] = None,
    ) -> None:
        self._settings = settings or get_voice_settings()
        self._speech = speech_provider
        self._brain = conversation_manager
        self._tools = list(tools) if tools else []
        self._tool_executor = tool_executor
        self._permission_manager = permission_manager
        self._session_store = session_store or conversation_manager.session_store
        self._retention_manager = retention_manager
        self._regional_tts = regional_tts
        self._sessions: Dict[str, VoiceSessionHandler] = {}

    @property
    def active_session_count(self) -> int:
        return len(self._sessions)

    def create_session(
        self,
        *,
        send_event: SendEventFn,
        initial_auth_token: Optional[str] = None,
        user_id: Optional[str] = None,
        user_role: str = "GUEST",
        user_name: Optional[str] = None,
        seller_id: Optional[str] = None,
    ) -> VoiceSessionHandler:
        handler = VoiceSessionHandler(
            speech_provider=self._speech,
            conversation_manager=self._brain,
            send_event=send_event,
            settings=self._settings,
            tools=self._tools,
            tool_executor=self._tool_executor,
            permission_manager=self._permission_manager,
            session_store=self._session_store,
            retention_manager=self._retention_manager,
            regional_tts=self._regional_tts,
            initial_auth_token=initial_auth_token,
            user_id=user_id,
            user_role=user_role,
            user_name=user_name,
            seller_id=seller_id,
        )
        self._sessions[handler.session_id] = handler
        return handler

    def register_session_id(self, old_id: str, handler: VoiceSessionHandler) -> None:
        self._sessions.pop(old_id, None)
        self._sessions[handler.session_id] = handler

    async def close_session_stream(self, session_id: str) -> None:
        handler = self._sessions.pop(session_id, None)
        if handler is not None:
            await handler.aclose(purge_memory=False)

    async def remove_session(self, session_id: str, *, purge_memory: Optional[bool] = None) -> None:
        handler = self._sessions.pop(session_id, None)
        if handler is not None:
            await handler.aclose(purge_memory=purge_memory)

    async def aclose_all(self) -> None:
        for sid in list(self._sessions.keys()):
            await self.remove_session(sid, purge_memory=True)
