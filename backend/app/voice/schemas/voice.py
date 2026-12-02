"""REST API request/response schemas for the FastAPI Voice Gateway."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field


class VoiceHealthResponse(BaseModel):
    status: str = "ok"
    sarvam_configured: bool
    gemini_configured: bool
    stt_model: str
    tts_model: str
    llm_model: str
    active_sessions: int = 0
    llm_warmup: Dict[str, Any] = Field(default_factory=dict)


class TTSStreamRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=3500)
    language_code: str = Field(default="hi-IN", min_length=2, max_length=32)
    speaker: Optional[str] = Field(default=None, max_length=64)
    output_audio_codec: Literal["mp3", "wav", "linear16", "opus", "aac", "flac", "mulaw", "alaw"] = "mp3"
    speech_sample_rate: Literal[8000, 16000, 22050, 24000] = 22050
    output_audio_bitrate: Literal["32k", "64k", "96k", "128k", "192k"] = "128k"
    pace: float = Field(default=1.0, ge=0.5, le=2.0)
    pitch: float = Field(default=0.0, ge=-0.5, le=0.5)
    loudness: float = Field(default=1.0, ge=0.1, le=2.5)
    temperature: float = Field(default=0.6, ge=0.01, le=1.0)
    enable_preprocessing: bool = True


class TranscribeResponse(BaseModel):
    text: str
    detected_language: Optional[str] = None
    language_confidence: Optional[float] = None
    mode: str
    request_id: Optional[str] = None


class SessionDeleteResponse(BaseModel):
    deleted: bool
    session_id: str
    reason: str
    purged_turns: int = 0
    raw_audio_stored: bool = False


class PrivacyPolicyStatusResponse(BaseModel):
    raw_audio_persisted: bool
    session_ttl_sec: float
    max_history_turns: int
    max_sessions: int
    active_sessions: int
    total_purged_sessions: int
    expired_purged_sessions: int
    explicit_deleted_sessions: int
    last_sweep_at: Optional[float] = None
