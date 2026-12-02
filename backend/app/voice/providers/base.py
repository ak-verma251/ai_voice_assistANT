"""Provider-agnostic speech interfaces (STT + TTS) for HunarLink Voice Assistant."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, AsyncIterator, Dict, List, Optional

from pydantic import BaseModel, Field


class STTMode(str, Enum):
    """Supported speech recognition output modes."""

    TRANSCRIBE = "transcribe"
    TRANSLATE = "translate"
    VERBATIM = "verbatim"
    TRANSLIT = "translit"
    CODEMIX = "codemix"


class TTSAudioFormat(str, Enum):
    """Supported synthesized audio output formats."""

    MP3 = "mp3"
    WAV = "wav"
    LINEAR16 = "linear16"
    OPUS = "opus"
    AAC = "aac"
    FLAC = "flac"
    MULAW = "mulaw"
    ALAW = "alaw"


class TranscriptSegment(BaseModel):
    """Timed transcript segment or word item."""

    text: str
    start: Optional[float] = None
    end: Optional[float] = None


class TranscriptResult(BaseModel):
    """Normalized result returned by batch/REST STT."""

    text: str
    detected_language: Optional[str] = None
    language_confidence: Optional[float] = None
    mode: STTMode = STTMode.TRANSCRIBE
    request_id: Optional[str] = None
    segments: List[TranscriptSegment] = Field(default_factory=list)
    raw_metadata: Dict[str, Any] = Field(default_factory=dict)


class StreamingTranscriptEvent(BaseModel):
    """Normalized event emitted by a live streaming STT session."""

    event_type: str  # "session.begin" | "vad.start" | "vad.end" | "transcript.partial" | "transcript.final" | "config.updated" | "session.end" | "error"
    text: str = ""
    detected_language: Optional[str] = None
    language_confidence: Optional[float] = None
    utterance_idx: Optional[int] = None
    is_final: bool = False
    is_fatal: bool = False
    error_code: Optional[str] = None
    start_s: Optional[float] = None
    end_s: Optional[float] = None
    request_id: Optional[str] = None


class AudioStreamConfig(BaseModel):
    """Configuration for opening a live streaming STT session."""

    language_code: str = "auto"
    mode: STTMode = STTMode.TRANSCRIBE
    sample_rate: int = 16000
    encoding: str = "linear16"
    stream_type: str = "balanced"
    endpointing: str = "vad"
    prompt: Optional[str] = None
    keyterms: List[str] = Field(default_factory=list)
    return_timestamps: bool = False
    vad_threshold: Optional[float] = None
    prefix_padding_ms: Optional[int] = None
    silence_duration_ms: Optional[int] = None
    min_speech_duration_ms: Optional[int] = None


class SynthesisResult(BaseModel):
    """Normalized result returned by non-streaming TTS."""

    audio_bytes: bytes
    content_type: str
    audio_format: TTSAudioFormat
    sample_rate: int
    language_code: str
    speaker: str
    request_id: Optional[str] = None


class LanguageSupportEntry(BaseModel):
    """Per-language capability descriptor for a speech provider."""

    language_code: str
    language_name: str
    native_name: str
    stt_supported: bool = False
    translation_supported: bool = False
    tts_supported: bool = False
    default_tts_speaker: Optional[str] = None
    notes: Optional[str] = None


class ProviderCapabilities(BaseModel):
    """Aggregated language and model capability summary for a provider."""

    provider_name: str
    stt_model: str
    tts_model: str
    auto_language_detection: bool = True
    streaming_stt_supported: bool = True
    streaming_tts_supported: bool = True
    languages: Dict[str, LanguageSupportEntry] = Field(default_factory=dict)


class StreamingSTTSession(ABC):
    """Lifecycle contract for an active realtime streaming STT session."""

    @abstractmethod
    async def __aenter__(self) -> "StreamingSTTSession":
        """Open the underlying streaming connection."""

    @abstractmethod
    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        """Close the underlying streaming connection cleanly."""

    @abstractmethod
    async def send_audio_chunk(self, audio_bytes: bytes) -> None:
        """Send a single incremental PCM audio chunk (never the full buffer)."""

    @abstractmethod
    async def flush(self) -> None:
        """Force finalization of buffered speech."""

    @abstractmethod
    async def end_turn(self) -> None:
        """Signal end of speech turn (for manual endpointing or explicit audio.end)."""

    @abstractmethod
    async def update_config(
        self,
        *,
        language_code: Optional[str] = None,
        mode: Optional[STTMode] = None,
        prompt: Optional[str] = None,
    ) -> None:
        """Dynamically reconfigure language, mode, or prompt mid-session."""

    @abstractmethod
    def receive_events(self) -> AsyncIterator[StreamingTranscriptEvent]:
        """Yield normalized transcript and VAD events from the stream."""

    @abstractmethod
    async def aclose(self) -> None:
        """Gracefully terminate the streaming session."""


class SpeechProviderInterface(ABC):
    """Abstract Speech Provider contract (decouples pipeline from Sarvam AI)."""

    @abstractmethod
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
    ) -> TranscriptResult:
        """Transcribe a complete short audio recording via REST API."""

    @abstractmethod
    def start_streaming_transcription(
        self,
        config: AudioStreamConfig,
    ) -> StreamingSTTSession:
        """Create an async context-managed realtime streaming STT session."""

    @abstractmethod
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
        enable_preprocessing: bool = True,
        dict_id: Optional[str] = None,
    ) -> SynthesisResult:
        """Synthesize text into complete audio bytes via REST API."""

    @abstractmethod
    def synthesize_stream(
        self,
        text: str,
        *,
        language_code: str,
        speaker: Optional[str] = None,
        audio_format: TTSAudioFormat = TTSAudioFormat.MP3,
        sample_rate: int = 22050,
        bitrate: str = "128k",
        pace: float = 1.0,
        pitch: float = 0.0,
        loudness: float = 1.0,
        temperature: float = 0.6,
        enable_preprocessing: bool = True,
        dict_id: Optional[str] = None,
    ) -> AsyncIterator[bytes]:
        """Stream synthesized audio bytes progressively as generated."""

    @abstractmethod
    def get_supported_languages(self) -> ProviderCapabilities:
        """Return exact STT/Translation/TTS capability matrix for this provider."""
