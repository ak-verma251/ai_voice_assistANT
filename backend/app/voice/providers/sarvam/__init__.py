"""Sarvam AI Speech Provider implementation (`saaras:v4` STT + `bulbul:v4-flash` TTS)."""

from __future__ import annotations

from typing import AsyncIterator, List, Optional

from ...config import VoiceSettings
from ..base import (
    AudioStreamConfig,
    ProviderCapabilities,
    SpeechProviderInterface,
    StreamingSTTSession,
    STTMode,
    SynthesisResult,
    TranscriptResult,
    TTSAudioFormat,
)
from .client import SarvamClientManager
from .exceptions import (
    SarvamAuthenticationError,
    SarvamBadRequestError,
    SarvamConfigurationError,
    SarvamError,
    SarvamNetworkError,
    SarvamRateLimitError,
    SarvamServiceUnavailableError,
    SarvamStreamError,
    SarvamTimeoutError,
    SarvamUnsupportedLanguageError,
)
from .language_config import build_sarvam_capabilities
from .speech_to_text import SarvamSpeechToText
from .streaming import SarvamStreamingSTTSession
from .text_to_speech import SarvamTextToSpeech


class SarvamSpeechProvider(SpeechProviderInterface):
    """Modular Sarvam AI provider conforming to SpeechProviderInterface."""

    def __init__(self, settings: Optional[VoiceSettings] = None) -> None:
        self._client_manager = SarvamClientManager(settings=settings)
        self._stt = SarvamSpeechToText(self._client_manager)
        self._tts = SarvamTextToSpeech(self._client_manager)
        resolved_settings = self._client_manager.settings
        self._capabilities = build_sarvam_capabilities(
            stt_model=resolved_settings.sarvam_stt_model,
            tts_model=resolved_settings.sarvam_tts_model,
            default_speaker_overrides=resolved_settings.get_sarvam_default_speaker_overrides(),
        )

    @property
    def client_manager(self) -> SarvamClientManager:
        return self._client_manager

    @property
    def tts_client(self) -> SarvamTextToSpeech:
        return self._tts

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
        return await self._stt.transcribe(
            audio_bytes,
            language_code=language_code,
            mode=mode,
            input_audio_codec=input_audio_codec,
            keyterms=keyterms,
            with_timestamps=with_timestamps,
            filename=filename,
        )

    def start_streaming_transcription(
        self,
        config: AudioStreamConfig,
    ) -> StreamingSTTSession:
        return SarvamStreamingSTTSession(self._client_manager, config)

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
        return await self._tts.synthesize(
            text,
            language_code=language_code,
            speaker=speaker,
            audio_format=audio_format,
            sample_rate=sample_rate,
            pace=pace,
            pitch=pitch,
            loudness=loudness,
            temperature=temperature,
            enable_preprocessing=enable_preprocessing,
            dict_id=dict_id,
        )

    async def synthesize_stream(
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
        async for chunk in self._tts.synthesize_stream(
            text,
            language_code=language_code,
            speaker=speaker,
            audio_format=audio_format,
            sample_rate=sample_rate,
            bitrate=bitrate,
            pace=pace,
            pitch=pitch,
            loudness=loudness,
            temperature=temperature,
            enable_preprocessing=enable_preprocessing,
            dict_id=dict_id,
        ):
            yield chunk

    def get_supported_languages(self) -> ProviderCapabilities:
        return self._capabilities

    async def aclose(self) -> None:
        await self._client_manager.aclose()


__all__ = [
    "SarvamAuthenticationError",
    "SarvamBadRequestError",
    "SarvamClientManager",
    "SarvamConfigurationError",
    "SarvamError",
    "SarvamNetworkError",
    "SarvamRateLimitError",
    "SarvamServiceUnavailableError",
    "SarvamSpeechProvider",
    "SarvamSpeechToText",
    "SarvamStreamError",
    "SarvamStreamingSTTSession",
    "SarvamTextToSpeech",
    "SarvamTimeoutError",
    "SarvamUnsupportedLanguageError",
]
