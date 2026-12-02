"""Speech provider interfaces and shared contracts."""

from .base import (
    AudioStreamConfig,
    LanguageSupportEntry,
    ProviderCapabilities,
    SpeechProviderInterface,
    StreamingSTTSession,
    StreamingTranscriptEvent,
    STTMode,
    SynthesisResult,
    TranscriptResult,
    TranscriptSegment,
    TTSAudioFormat,
)

__all__ = [
    "AudioStreamConfig",
    "LanguageSupportEntry",
    "ProviderCapabilities",
    "SpeechProviderInterface",
    "StreamingSTTSession",
    "StreamingTranscriptEvent",
    "STTMode",
    "SynthesisResult",
    "TranscriptResult",
    "TranscriptSegment",
    "TTSAudioFormat",
]
