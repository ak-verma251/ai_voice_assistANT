"""Validated JSON event schemas for the HunarLink Voice WebSocket protocol."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, TypeAdapter

# ---------------------------------------------------------------------------
# Client -> Server Events
# ---------------------------------------------------------------------------


class SessionStartEvent(BaseModel):
    """Initialize or resume an authenticated voice session."""

    type: Literal["session.start"] = "session.start"
    preferred_language: str = Field(default="auto", max_length=32)
    speaker: Optional[str] = Field(default=None, max_length=64)
    sample_rate: Literal[8000, 16000] = 16000
    encoding: Literal["linear16", "pcm_s16le"] = "linear16"
    binary_framing: Literal["hlva_v1", "raw_pcm"] = "hlva_v1"
    tts_codec: Literal["mp3", "wav", "linear16", "opus", "aac", "flac"] = "mp3"
    tts_sample_rate: Literal[8000, 16000, 22050, 24000] = 22050
    native_fallback_enabled: bool = True
    auth_token: Optional[str] = Field(default=None, max_length=4096)
    page_context: Optional[Dict[str, Any]] = None
    resume_session_id: Optional[str] = Field(default=None, max_length=128)
    resume_token: Optional[str] = Field(default=None, max_length=256)


class AudioChunkEvent(BaseModel):
    """JSON-encoded base64 audio fallback event (prefer binary `hlva_v1` frames for live audio)."""

    type: Literal["audio.chunk"] = "audio.chunk"
    audio_b64: str = Field(..., min_length=4, max_length=100_000)
    seq: int = Field(default=0, ge=0)
    sample_rate: Literal[8000, 16000] = 16000
    encoding: Literal["linear16", "pcm_s16le"] = "linear16"


class AudioEndEvent(BaseModel):
    """Explicit end-of-speech turn marker from client."""

    type: Literal["audio.end"] = "audio.end"
    turn_id: Optional[str] = Field(default=None, max_length=64)


class ConversationCancelEvent(BaseModel):
    """Immediate barge-in / cancellation signal from client."""

    type: Literal["conversation.cancel"] = "conversation.cancel"
    response_id: Optional[str] = Field(default=None, max_length=64)
    reason: str = Field(default="user_cancel", max_length=64)


class LanguageChangeEvent(BaseModel):
    """Mid-conversation language and/or voice switch request."""

    type: Literal["language.change"] = "language.change"
    preferred_language: str = Field(..., min_length=2, max_length=32)
    speaker: Optional[str] = Field(default=None, max_length=64)


class SessionEndEvent(BaseModel):
    """Graceful session termination request."""

    type: Literal["session.end"] = "session.end"
    reason: str = Field(default="client_closed", max_length=64)


class SessionClearEvent(BaseModel):
    """Explicit user request to purge conversation memory and rotate session."""

    type: Literal["session.clear"] = "session.clear"
    reason: str = Field(default="user_clear", max_length=64)


ClientEvent = Union[
    SessionStartEvent,
    AudioChunkEvent,
    AudioEndEvent,
    ConversationCancelEvent,
    LanguageChangeEvent,
    SessionEndEvent,
    SessionClearEvent,
]

_CLIENT_EVENT_ADAPTER = TypeAdapter(ClientEvent)


def parse_client_event(payload: Dict[str, Any]) -> ClientEvent:
    """Validate an incoming JSON payload against the Client -> Server event union."""
    return _CLIENT_EVENT_ADAPTER.validate_python(payload)


# ---------------------------------------------------------------------------
# Server -> Client Events
# ---------------------------------------------------------------------------


class SessionReadyEvent(BaseModel):
    """Server confirmation that the session is initialized and ready for audio."""

    type: Literal["session.ready"] = "session.ready"
    session_id: str
    resume_token: Optional[str] = None
    user_role: str
    active_language: str
    tts_mode: Literal["sarvam", "gateway_fallback", "native_fallback", "text_only"]
    sarvam_tts_supported: bool
    native_voice_candidates: List[str] = Field(default_factory=list)
    audio_protocol: Dict[str, Any] = Field(default_factory=dict)
    capabilities: Dict[str, Any] = Field(default_factory=dict)


class TranscriptPartialEvent(BaseModel):
    """Interim streaming transcription update."""

    type: Literal["transcript.partial"] = "transcript.partial"
    session_id: str
    turn_id: str
    text: str
    detected_language: Optional[str] = None


class TranscriptFinalEvent(BaseModel):
    """Finalized user utterance transcript."""

    type: Literal["transcript.final"] = "transcript.final"
    session_id: str
    turn_id: str
    text: str
    detected_language: Optional[str] = None
    confidence: Optional[float] = None


class AssistantThinkingEvent(BaseModel):
    """Reasoning / tool execution progress indicator."""

    type: Literal["assistant.thinking"] = "assistant.thinking"
    session_id: str
    response_id: str
    stage: Literal["reasoning", "tool_call", "synthesizing"] = "reasoning"
    tool_name: Optional[str] = None


class AssistantTextEvent(BaseModel):
    """Assistant response text delta or finalized message with TTS routing metadata."""

    type: Literal["assistant.text"] = "assistant.text"
    session_id: str
    response_id: str
    delta: str = ""
    full_text: str = ""
    is_final: bool = False
    language_code: str
    tts_mode: Literal["sarvam", "gateway_fallback", "native_fallback", "text_only"]
    native_voice_candidates: List[str] = Field(default_factory=list)
    requires_confirmation: bool = False


class AssistantAudioChunkEvent(BaseModel):
    """Progressive synthesized TTS audio chunk tagged with session_id and response_id."""

    type: Literal["assistant.audio.chunk"] = "assistant.audio.chunk"
    session_id: str
    response_id: str
    seq: int = Field(..., ge=0)
    codec: str
    sample_rate: int
    audio_b64: str


class AssistantAudioCompleteEvent(BaseModel):
    """Signals completion of TTS audio streaming for a response_id."""

    type: Literal["assistant.audio.complete"] = "assistant.audio.complete"
    session_id: str
    response_id: str
    total_chunks: int = Field(default=0, ge=0)
    tts_mode: Literal["sarvam", "gateway_fallback", "native_fallback", "text_only"]
    latency_ms: int = Field(default=0, ge=0)


class AssistantInterruptedEvent(BaseModel):
    """Confirms active assistant response cancellation due to barge-in or user stop."""

    type: Literal["assistant.interrupted"] = "assistant.interrupted"
    session_id: str
    response_id: Optional[str] = None
    reason: str = "barge_in"


class AssistantErrorEvent(BaseModel):
    """Structured error event emitted over the WebSocket."""

    type: Literal["assistant.error"] = "assistant.error"
    session_id: Optional[str] = None
    code: str
    message: str
    recoverable: bool = True
    response_id: Optional[str] = None


ServerEvent = Union[
    SessionReadyEvent,
    TranscriptPartialEvent,
    TranscriptFinalEvent,
    AssistantThinkingEvent,
    AssistantTextEvent,
    AssistantAudioChunkEvent,
    AssistantAudioCompleteEvent,
    AssistantInterruptedEvent,
    AssistantErrorEvent,
]
