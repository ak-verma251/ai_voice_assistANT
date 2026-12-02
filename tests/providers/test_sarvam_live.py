"""Live integration smoke tests against Sarvam AI APIs (`saaras:v4` & `bulbul:v4-flash`).

Skipped automatically unless `SARVAM_API_KEY` is configured in environment / `.env`.
"""

from __future__ import annotations

import asyncio
import io
import wave

import pytest

from backend.app.voice.config import get_voice_settings
from backend.app.voice.providers import AudioStreamConfig, STTMode, TTSAudioFormat
from backend.app.voice.providers.sarvam import SarvamSpeechProvider

_HAS_SARVAM_KEY = bool(get_voice_settings().get_sarvam_api_key())
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not _HAS_SARVAM_KEY, reason="SARVAM_API_KEY not configured in .env"),
]


@pytest.mark.asyncio
async def test_live_tts_http_stream_supported_languages() -> None:
    provider = SarvamSpeechProvider()
    try:
        samples = [
            ("hi-IN", "नमस्ते, हुनरलिंक में आपका स्वागत है।"),
            ("en-IN", "Welcome to HunarLink, your Kashmiri craft guide."),
            ("pa-IN", "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਹੁਨਰਲਿੰਕ ਵਿੱਚ ਤੁਹਾਡਾ ਸੁਆਗਤ ਹੈ।"),
        ]
        for lang, text in samples:
            chunks = [
                chunk
                async for chunk in provider.synthesize_stream(
                    text,
                    language_code=lang,
                    audio_format=TTSAudioFormat.MP3,
                )
            ]
            assert len(chunks) >= 1
            assert sum(len(c) for c in chunks) > 1000
    finally:
        await provider.aclose()


@pytest.mark.asyncio
async def test_live_tts_ws_stream_hindi() -> None:
    provider = SarvamSpeechProvider()
    try:
        async with provider.tts_client.connect_ws_stream(language_code="hi-IN") as ws_tts:
            await ws_tts.send_text("जी बिल्कुल, मैं पश्मीना शॉल खोजने में मदद कर सकती हूँ।")
            await ws_tts.flush()
            chunks = [c async for c in ws_tts.iter_audio_chunks()]
        assert len(chunks) >= 1
        assert sum(len(c) for c in chunks) > 1000
    finally:
        await provider.aclose()


@pytest.mark.asyncio
async def test_live_stt_rest_and_realtime_roundtrip() -> None:
    provider = SarvamSpeechProvider()
    try:
        tts_wav = await provider.synthesize(
            "नमस्ते, पश्मीना शॉल की कीमत क्या है?",
            language_code="hi-IN",
            speaker="kavya_hi_conversational",
            audio_format=TTSAudioFormat.WAV,
            sample_rate=16000,
        )
        assert len(tts_wav.audio_bytes) > 10000

        # Verify REST Saaras v4 modes
        rest_transcribe = await provider.transcribe(
            tts_wav.audio_bytes, language_code="auto", mode=STTMode.TRANSCRIBE
        )
        assert rest_transcribe.detected_language == "hi-IN"
        assert "पश्मीना" in rest_transcribe.text or "नमस्ते" in rest_transcribe.text

        rest_translate = await provider.transcribe(
            tts_wav.audio_bytes, language_code="auto", mode=STTMode.TRANSLATE
        )
        assert rest_translate.detected_language == "hi-IN"
        assert "pashmina" in rest_translate.text.lower() or "shawl" in rest_translate.text.lower()

        # Verify Realtime Streaming WS Saaras v4 with raw 16kHz PCM + early exit on transcript.final
        with wave.open(io.BytesIO(tts_wav.audio_bytes), "rb") as wf:
            pcm = wf.readframes(wf.getnframes())
            sample_rate = wf.getframerate()

        pcm_with_silence = pcm + (b"\x00\x00" * int(sample_rate * 1.5))
        cfg = AudioStreamConfig(
            language_code="auto",
            mode=STTMode.TRANSCRIBE,
            sample_rate=sample_rate,
            encoding="linear16",
            stream_type="balanced",
        )
        async with provider.start_streaming_transcription(cfg) as stt_ws:
            async def _send_chunks() -> None:
                for offset in range(0, len(pcm_with_silence), 3200):
                    await stt_ws.send_audio_chunk(pcm_with_silence[offset : offset + 3200])
                    await asyncio.sleep(0.01)
                await stt_ws.flush()

            sender_task = asyncio.create_task(_send_chunks())
            final_event = None
            async for evt in stt_ws.receive_events():
                if evt.event_type == "transcript.final":
                    final_event = evt
                    break
            await sender_task

        assert final_event is not None
        assert final_event.detected_language == "hi-IN"
        assert len(final_event.text) > 0
    finally:
        await provider.aclose()
