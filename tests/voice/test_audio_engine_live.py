"""Live Speech-to-Speech FastAPI WebSocket integration test for Phase 5.

Exercises the complete pipeline over `WS /api/v1/voice/ws`:
  hlva_v1 binary PCM chunks -> Sarvam Saaras v4 -> LanguageManager ->
  Gemini Brain -> Sarvam Bulbul v4 Flash streaming MP3 chunks -> client.
Skipped automatically unless SARVAM_API_KEY and GEMINI_API_KEY are set in `.env`.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_voice_app
from backend.app.voice.audio import AudioChunkManager, encode_hlva_frame, wav_bytes_to_pcm16
from backend.app.voice.config import get_voice_settings

_SETTINGS = get_voice_settings()
_HAS_KEYS = bool(_SETTINGS.get_sarvam_api_key() and _SETTINGS.get_gemini_api_key())

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not _HAS_KEYS, reason="SARVAM_API_KEY and GEMINI_API_KEY required in .env"),
]


def test_live_websocket_speech_to_speech_hindi() -> None:
    # Let TestClient manage the VoiceGatewayRuntime inside a single lifespan event loop
    app = create_voice_app(settings=_SETTINGS)

    with TestClient(app) as client:
        # 1. Generate a real 16 kHz WAV utterance in Hindi via the gateway TTS stream proxy
        tts_res = client.post(
            "/api/v1/voice/tts/stream",
            json={
                "text": "नमस्ते, हुनरलिंक में पश्मीना शॉल के बारे में बताइए।",
                "language_code": "hi-IN",
                "speaker": "kavya_hi_conversational",
                "output_audio_codec": "wav",
                "speech_sample_rate": 16000,
            },
        )
        assert tts_res.status_code == 200
        pcm_bytes, sample_rate, _ch = wav_bytes_to_pcm16(tts_res.content)
        assert sample_rate == 16000

        # 2. Run full-duplex speech-to-speech turn over WebSocket
        with client.websocket_connect("/api/v1/voice/ws") as ws:
            ws.send_json(
                {
                    "type": "session.start",
                    "preferred_language": "auto",
                    "sample_rate": 16000,
                    "binary_framing": "hlva_v1",
                    "tts_codec": "mp3",
                }
            )
            ready = ws.receive_json()
            assert ready["type"] == "session.ready"
            session_id = ready["session_id"]

            # Stream 160ms PCM chunks (5120 bytes) + 1.2s trailing silence
            padded = pcm_bytes + (b"\x00\x00" * int(16000 * 1.2))
            for seq, chunk in enumerate(AudioChunkManager.slice_chunks(padded, 5120)):
                ws.send_bytes(encode_hlva_frame(chunk, seq=seq, sample_rate=16000))
                time.sleep(0.01)

            ws.send_json({"type": "audio.end"})

            events = []
            while True:
                evt = ws.receive_json()
                events.append(evt)
                if evt["type"] == "assistant.error":
                    pytest.fail(f"Unexpected WebSocket assistant.error: {evt}")
                if evt["type"] == "assistant.audio.complete":
                    break

            event_types = [e["type"] for e in events]
            assert "transcript.final" in event_types
            assert "assistant.text" in event_types
            assert "assistant.audio.chunk" in event_types

            final_transcript = next(e for e in events if e["type"] == "transcript.final")
            assert final_transcript["detected_language"] == "hi-IN"
            assert len(final_transcript["text"]) > 0

            audio_chunks = [e for e in events if e["type"] == "assistant.audio.chunk"]
            assert len(audio_chunks) >= 1
            assert all(c["session_id"] == session_id for c in audio_chunks)

            ws.send_json({"type": "session.end"})
