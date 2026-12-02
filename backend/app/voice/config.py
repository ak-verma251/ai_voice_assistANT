"""Centralized environment-backed configuration for the HunarLink Voice Assistant."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field, PrivateAttr, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"


class VoiceSettings(BaseSettings):
    """Typed runtime settings loaded from environment variables and optional `.env`."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Literal["development", "staging", "production"] = "development"

    # Secret API keys (masked in repr/logs via SecretStr)
    sarvam_api_key: Optional[SecretStr] = Field(default=None, alias="SARVAM_API_KEY")
    gemini_api_key: Optional[SecretStr] = Field(default=None, alias="GEMINI_API_KEY")

    # Sarvam API base URLs
    sarvam_rest_base_url: str = "https://api.sarvam.ai"
    sarvam_ws_base_url: str = "wss://api.sarvam.ai"

    # Sarvam STT (Saaras v4)
    sarvam_stt_model: str = "saaras:v4"
    sarvam_stt_default_mode: Literal[
        "transcribe", "translate", "verbatim", "translit", "codemix"
    ] = "transcribe"
    sarvam_stt_sample_rate: Literal[8000, 16000] = 16000
    sarvam_stt_stream_type: Literal["fast", "balanced", "simulated"] = "balanced"
    sarvam_stt_enable_keyterms: bool = True

    # Sarvam TTS (Bulbul v4 Flash)
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_tts_default_speaker: str = "kavya_hi_conversational"
    sarvam_tts_hindi_speaker: str = "kavya_hi_conversational"
    sarvam_tts_english_speaker: str = "simran_en_customer"
    sarvam_tts_punjabi_speaker: str = "anand_pa_conversation"
    sarvam_tts_default_codec: Literal[
        "mp3", "linear16", "mulaw", "alaw", "opus", "flac", "aac", "wav"
    ] = "mp3"
    sarvam_tts_default_bitrate: Literal["32k", "64k", "96k", "128k", "192k"] = "128k"
    sarvam_tts_sample_rate: Literal[8000, 16000, 22050, 24000] = 22050
    sarvam_tts_enable_preprocessing: bool = True

    # Installed & Remote Regional Fallback TTS Engines
    enable_regional_tts_fallback: bool = True
    regional_tts_models_dir: str = str(PROJECT_ROOT / "models" / "tts")
    dogri_tts_model_name: str = "mms-dgo"
    dogri_tts_model_file: str = "model.onnx"
    dogri_tts_tokens_file: str = "tokens.txt"
    dogri_tts_voice_name: str = "mms-dgo-vits"
    dogri_tts_speed: float = Field(default=1.12, ge=0.5, le=2.0)
    dogri_tts_num_threads: int = Field(default=6, ge=1, le=16)
    edge_tts_urdu_voice: str = "ur-IN-GulNeural"
    kashmiri_tts_enabled: bool = True
    kashmiri_tts_model_name: str = "GAASH-Lab/Matcha-TTS-Kashmiri-Demo"
    kashmiri_tts_space_url: str = "https://gaash-lab-matcha-tts-kashmiri-demo.hf.space"
    kashmiri_tts_default_voice: Literal["Female", "Male"] = "Female"
    kashmiri_tts_quality: Literal["Low (fast)", "Medium", "High"] = "Low (fast)"
    kashmiri_tts_timeout_sec: float = Field(default=25.0, ge=3.0, le=120.0)

    # Timeouts & Retries
    sarvam_rest_timeout_sec: float = Field(default=15.0, ge=1.0, le=120.0)
    sarvam_stream_connect_timeout_sec: float = Field(default=10.0, ge=1.0, le=60.0)
    sarvam_max_retries: int = Field(default=2, ge=0, le=5)
    sarvam_retry_base_delay_sec: float = Field(default=0.5, ge=0.05, le=10.0)
    sarvam_prefer_ipv4: bool = True

    # Gemini Conversation Brain (Phase 4)
    gemini_model: str = "gemini-4-hydrogen"
    gemini_fallback_models: str = (
        "gemini-3.5-flash-lite,gemini-3.5-flash,gemini-3.6-flash,gemini-3.7-flash,"
        "gemini-3.8-flash,gemini-3.1-flash-lite,gemini-2.5-flash,gemini-2.5-flash-lite"
    )
    gemini_timeout_sec: float = Field(default=15.0, ge=5.0, le=60.0)
    gemini_model_cooldown_sec: float = Field(default=300.0, ge=10.0, le=3600.0)
    gemini_temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    gemini_max_output_tokens: int = Field(default=320, ge=64, le=2048)
    brain_max_history_turns: int = Field(default=8, ge=1, le=30)
    brain_max_tool_rounds: int = Field(default=3, ge=1, le=8)

    # Real-Time Audio & WebSocket Engine (Phase 5)
    audio_max_frame_bytes: int = Field(default=32_768, ge=1024, le=131_072)
    audio_max_turn_bytes: int = Field(default=1_920_000, ge=32_000, le=10_000_000)
    audio_chunk_queue_size: int = Field(default=128, ge=16, le=1024)
    vad_rms_speech_threshold: float = Field(default=1500.0, ge=50.0, le=10000.0)
    vad_barge_in_consecutive_frames: int = Field(default=3, ge=1, le=10)
    ws_idle_timeout_sec: float = Field(default=120.0, ge=15.0, le=3600.0)
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"

    # Security, JWT Auth & HunarLink Service Adapter (Phase 6)
    jwt_secret_key: Optional[SecretStr] = Field(default=None, alias="JWT_SECRET_KEY")
    jwt_algorithm: str = "HS256"
    jwt_ttl_sec: int = Field(default=3600, ge=60, le=86400)
    voice_allow_dev_demo_auth: bool = False
    voice_require_rest_auth: bool = False
    hunarlink_backend_base_url: Optional[str] = Field(
        default=None, alias="HUNARLINK_BACKEND_BASE_URL"
    )
    hunarlink_backend_timeout_sec: float = Field(default=5.0, ge=1.0, le=30.0)
    tool_confirmation_ttl_sec: float = Field(default=180.0, ge=30.0, le=600.0)

    # Conversation Memory & Privacy (Phase 8)
    memory_session_ttl_sec: float = Field(default=1800.0, ge=1.0, le=86400.0)
    memory_max_sessions: int = Field(default=500, ge=2, le=50_000)
    memory_cleanup_interval_sec: float = Field(default=60.0, ge=1.0, le=3600.0)
    memory_persist_raw_audio: bool = False
    memory_max_message_chars: int = Field(default=4000, ge=256, le=32768)

    _ephemeral_dev_jwt_secret: Optional[str] = PrivateAttr(default=None)

    @field_validator("sarvam_stt_sample_rate", "sarvam_tts_sample_rate", mode="before")
    @classmethod
    def _coerce_sample_rate_int(cls, value: object) -> object:
        """Coerce string sample rates from `.env` before Pydantic `Literal[int]` checks."""
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
        return value

    def get_cors_origins_list(self) -> list[str]:
        """Return configured CORS allow-list origins."""
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]

    def get_gemini_fallback_list(self) -> list[str]:
        """Return deduplicated ordered Gemini model candidates."""
        raw = [self.gemini_model] + [
            m.strip() for m in self.gemini_fallback_models.split(",") if m.strip()
        ]
        deduped: list[str] = []
        for m in raw:
            if m and m not in deduped:
                deduped.append(m)
        return deduped

    def resolve_regional_models_dir(self) -> Path:
        """Resolve local regional TTS models root cleanly regardless of process working directory."""
        raw = Path(self.regional_tts_models_dir)
        if raw.is_absolute() or raw.exists():
            return raw
        return PROJECT_ROOT / raw

    def get_sarvam_default_speaker_overrides(self) -> dict[str, str]:
        """Return configured default Bulbul speaker personas keyed by canonical BCP-47 tag."""
        raw = {
            "hi-IN": (self.sarvam_tts_hindi_speaker or self.sarvam_tts_default_speaker).strip(),
            "en-IN": (self.sarvam_tts_english_speaker or "").strip(),
            "pa-IN": (self.sarvam_tts_punjabi_speaker or "").strip(),
        }
        return {k: v for k, v in raw.items() if v}

    def get_sarvam_api_key(self) -> str:
        """Return raw Sarvam API key string or empty string if unset."""
        if self.sarvam_api_key is None:
            return ""
        return self.sarvam_api_key.get_secret_value().strip()

    def get_gemini_api_key(self) -> str:
        """Return raw Gemini API key string or empty string if unset."""
        if self.gemini_api_key is None:
            return ""
        return self.gemini_api_key.get_secret_value().strip()

    def get_jwt_secret_key(self) -> str:
        """Return configured JWT HMAC secret, or a process-local CSPRNG fallback outside production."""
        if self.jwt_secret_key is not None:
            val = self.jwt_secret_key.get_secret_value().strip()
            if val:
                return val
        if self.environment == "production":
            return ""
        if self._ephemeral_dev_jwt_secret is None:
            self._ephemeral_dev_jwt_secret = secrets.token_urlsafe(48)
        return self._ephemeral_dev_jwt_secret


@lru_cache(maxsize=1)
def get_voice_settings() -> VoiceSettings:
    """Return cached VoiceSettings singleton."""
    return VoiceSettings()
