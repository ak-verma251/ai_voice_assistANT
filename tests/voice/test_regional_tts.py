"""Tests for regional voices: Dogri (MMS ONNX), Kashmiri (Matcha-TTS), Urdu (edge-tts), and Punjabi (Sarvam)."""

from __future__ import annotations

import base64
import io
from pathlib import Path
from unittest.mock import AsyncMock
import wave

# Import `regional_tts` before `backend.app.main` to regression-guard against circular imports.
from backend.app.voice.providers.regional_tts import (
    RegionalTTSProvider,
    normalize_dogri_tts_text,
    normalize_kashmiri_tts_text,
)

from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from backend.app.main import create_voice_app
from backend.app.voice.audio import encode_hlva_frame
from backend.app.voice.config import VoiceSettings
from backend.app.voice.providers.base import StreamingTranscriptEvent
from backend.app.voice.runtime import VoiceGatewayRuntime
from backend.app.voice.services.language_manager import TTSStrategy
from tests.voice.test_audio_engine import FakeLLM, FakeSpeechProvider, _sine_pcm16


def _regional_settings(*, kashmiri_enabled: bool = True) -> VoiceSettings:
    return VoiceSettings(
        sarvam_api_key=SecretStr("test-sarvam-key"),
        gemini_api_key=SecretStr("test-gemini-key"),
        enable_regional_tts_fallback=True,
        kashmiri_tts_enabled=kashmiri_enabled,
        vad_rms_speech_threshold=600.0,
        vad_barge_in_consecutive_frames=2,
    )


def _sample_wav_22k() -> bytes:
    pcm = _sine_pcm16(amplitude=3500, samples=11_025)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(pcm)
    return buf.getvalue()


def test_dogri_tts_text_normalizer_handles_currency_ids_nfd_and_vocab() -> None:
    sample = "ब\u095cा खरा पश्मीना शाल ₹36,000 दी ऐ। लेज़र किउ-आर (Laser QR) जी.आई. (GI) 100% GI-tagged ऑर्डर HL-ORD-2026-7814 ते GI-tag।"
    normalized = normalize_dogri_tts_text(sample)

    assert "₹" not in normalized
    assert "%" not in normalized
    assert "36" not in normalized
    assert "HL" not in normalized
    assert "\u095c" not in normalized
    assert "ब\u0921\u093cा" in normalized
    assert "छत्तीस हज़ार रुपए" in normalized
    assert "सौ प्रतिशत" in normalized
    assert "जी आई टैग्ड" in normalized
    assert "जी आई टैग" in normalized
    assert "टी ए जी" not in normalized
    assert "क्यू आर" not in normalized
    assert "जी - आई" not in normalized
    assert "जी आई" in normalized
    assert "पश्मीना" in normalized

    tokens_path = Path("models/tts/mms-dgo/tokens.txt")
    if tokens_path.is_file():
        vocab = {
            line.rsplit(" ", 1)[0]
            for line in tokens_path.read_text(encoding="utf-8").splitlines()
            if line
        }
        assert all(ch in vocab for ch in normalized), f"Unexpected char in normalized text: {normalized}"


def test_kashmiri_tts_text_normalizer_preserves_currency_and_script() -> None:
    sample = "پشمینہ شالُک مۆل چھُ ₹36,000 تہٕ کٲشُر کٲم۔"
    normalized = normalize_kashmiri_tts_text(sample)

    assert "₹" not in normalized
    assert "36000 رۄپیہِ" in normalized
    assert "\u06C6" not in normalized
    assert "\u0672" not in normalized
    assert "۔" not in normalized


def test_regional_gateway_handles_dogri_kashmiri_urdu_punjabi_and_fallback() -> None:
    # 1. When Kashmiri Space fallback is disabled, ks-IN cleanly uses native_fallback + 422
    provider_no_ks = RegionalTTSProvider(settings=_regional_settings(kashmiri_enabled=False))
    assert provider_no_ks.is_available("ur-IN") is True
    assert provider_no_ks.is_available("doi-IN") is True
    assert provider_no_ks.is_available("ks-IN") is False

    rt_no_ks = VoiceGatewayRuntime(
        settings=_regional_settings(kashmiri_enabled=False),
        speech_provider=FakeSpeechProvider(),
        llm_provider=FakeLLM(),
    )
    assert rt_no_ks.language_manager.resolve_tts_plan("ks-IN").strategy == TTSStrategy.NATIVE_FALLBACK
    with TestClient(create_voice_app(runtime=rt_no_ks, settings=_regional_settings(kashmiri_enabled=False))) as c_no_ks:
        ks_422 = c_no_ks.post(
            "/api/v1/voice/tts/stream",
            json={"text": "پشمینہ شال کٲشُر چھُ", "language_code": "ks-IN"},
        )
        assert ks_422.status_code == 422

    # 2. Full regional routing (Dogri MMS ONNX, Kashmiri Matcha, Urdu edge-tts, Punjabi Sarvam)
    provider = RegionalTTSProvider(settings=_regional_settings(kashmiri_enabled=True))
    assert provider.is_available("ks-IN") is True

    speech = FakeSpeechProvider(
        streaming_turns=[
            [
                StreamingTranscriptEvent(
                    event_type="transcript.final",
                    text="मिगी पश्मीना शाल दा मुल्ल दस्सो",
                    detected_language="doi-IN",
                    is_final=True,
                )
            ],
            [
                StreamingTranscriptEvent(
                    event_type="transcript.final",
                    text="پشمینہ شال کٲشُر چھُ؟",
                    detected_language="ks-IN",
                    is_final=True,
                )
            ],
        ]
    )
    llm = FakeLLM(reply_text="एह् पश्मीना शाल ₹36,000 दी ऐ। तुस आर्डर कर सकदे ओ।")
    runtime = VoiceGatewayRuntime(
        settings=_regional_settings(kashmiri_enabled=True),
        speech_provider=speech,
        llm_provider=llm,
    )
    assert runtime.regional_tts is not None
    runtime.regional_tts._synthesize_kashmiri_wav_bytes = AsyncMock(return_value=_sample_wav_22k())  # type: ignore[method-assign]

    assert runtime.language_manager.resolve_tts_plan("doi-IN").strategy == TTSStrategy.GATEWAY_FALLBACK
    assert runtime.language_manager.resolve_tts_plan("ks-IN").strategy == TTSStrategy.GATEWAY_FALLBACK
    assert runtime.language_manager.resolve_tts_plan("ur-IN").strategy == TTSStrategy.GATEWAY_FALLBACK
    assert runtime.language_manager.resolve_tts_plan("pa-IN").strategy == TTSStrategy.SARVAM_TTS

    app = create_voice_app(runtime=runtime, settings=_regional_settings(kashmiri_enabled=True))
    pcm = _sine_pcm16(amplitude=4000, samples=1280)

    with TestClient(app) as client:
        # REST `/tts/stream` synthesizes Dogri WAV audio
        doi_rest = client.post(
            "/api/v1/voice/tts/stream",
            json={
                "text": "ब\u095cा खरा पश्मीना शाल ₹36,000 दी ऐ।",
                "language_code": "doi-IN",
                "output_audio_codec": "wav",
            },
        )
        assert doi_rest.status_code == 200
        assert doi_rest.content[:4] == b"RIFF"
        assert len(doi_rest.content) > 10_000

        # REST `/tts/stream` synthesizes Kashmiri WAV audio
        ks_rest = client.post(
            "/api/v1/voice/tts/stream",
            json={
                "text": "پشمینہ شال کٲشُر چھُ",
                "language_code": "ks-IN",
                "output_audio_codec": "wav",
            },
        )
        assert ks_rest.status_code == 200
        assert ks_rest.content[:4] == b"RIFF"
        assert len(ks_rest.content) > 10_000

        # WebSocket session streams Dogri linear16 (16kHz) and switches cleanly to Kashmiri linear16 (22.05kHz)
        with client.websocket_connect("/api/v1/voice/ws") as ws:
            ws.send_json({"type": "session.start", "preferred_language": "doi-IN"})
            ready = ws.receive_json()
            assert ready["type"] == "session.ready"
            assert ready["tts_mode"] == "gateway_fallback"
            assert ready["sarvam_tts_supported"] is False

            ws.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws.send_json({"type": "audio.end"})

            dgo_events = []
            while True:
                ev = ws.receive_json()
                dgo_events.append(ev)
                if ev["type"] == "assistant.audio.complete":
                    break

            dgo_chunks = [e for e in dgo_events if e["type"] == "assistant.audio.chunk"]
            assert len(dgo_chunks) >= 2
            assert all(c["codec"] == "linear16" and c["sample_rate"] == 16000 for c in dgo_chunks)
            dgo_pcm_out = b"".join(base64.b64decode(c["audio_b64"]) for c in dgo_chunks)
            assert len(dgo_pcm_out) > 10_000
            assert len(dgo_pcm_out) % 2 == 0
            assert next(e for e in dgo_events if e["type"] == "assistant.audio.complete")["tts_mode"] == "gateway_fallback"

            ws.send_json({"type": "language.change", "preferred_language": "ks-IN"})
            while True:
                sw = ws.receive_json()
                if sw["type"] == "session.ready":
                    assert sw["tts_mode"] == "gateway_fallback"
                    break

            ws.send_bytes(encode_hlva_frame(pcm, seq=1, sample_rate=16000))
            ws.send_json({"type": "audio.end"})

            ks_events = []
            while True:
                ev = ws.receive_json()
                ks_events.append(ev)
                if ev["type"] == "assistant.audio.complete":
                    break

            ks_chunks = [e for e in ks_events if e["type"] == "assistant.audio.chunk"]
            assert len(ks_chunks) >= 2
            assert all(c["codec"] == "linear16" and c["sample_rate"] == 22050 for c in ks_chunks)
            assert next(e for e in ks_events if e["type"] == "assistant.audio.complete")["tts_mode"] == "gateway_fallback"


def test_env_model_settings_override_all_engines() -> None:
    custom = VoiceSettings(
        sarvam_api_key=SecretStr("test-sarvam-key"),
        gemini_api_key=SecretStr("test-gemini-key"),
        sarvam_stt_model="saaras:v4-custom",
        sarvam_tts_model="bulbul:v4-custom",
        sarvam_tts_punjabi_speaker="harpreet_pa_narration",
        sarvam_stt_sample_rate="16000",  # type: ignore[arg-type]
        sarvam_tts_sample_rate="22050",  # type: ignore[arg-type]
        gemini_model="gemini-custom-pro",
        gemini_fallback_models="gemini-3.5-flash,gemini-3.1-flash-lite",
        edge_tts_urdu_voice="ur-PK-AsadNeural",
        dogri_tts_model_name="mms-dgo",
        dogri_tts_voice_name="custom-dgo-voice",
        kashmiri_tts_model_name="custom/matcha-ks",
        kashmiri_tts_default_voice="Male",
    )
    from backend.app.voice.providers.sarvam import SarvamSpeechProvider
    from backend.app.voice.services.language_manager import LanguageManager

    sarvam = SarvamSpeechProvider(settings=custom)
    caps = sarvam.get_supported_languages()
    assert caps.stt_model == "saaras:v4-custom"
    assert caps.tts_model == "bulbul:v4-custom"
    assert caps.languages["pa-IN"].default_tts_speaker == "harpreet_pa_narration"

    lm = LanguageManager(provider_capabilities=caps)
    assert lm.get_capability("pa-IN").default_sarvam_speaker == "harpreet_pa_narration"  # type: ignore[union-attr]
    assert lm.get_capability("ks-IN").stt_model == "saaras:v4-custom"  # type: ignore[union-attr]

    reg = RegionalTTSProvider(settings=custom)
    assert reg.describe_language("ur-IN")["model_name"] == "ur-PK-AsadNeural"  # type: ignore[index]
    assert reg.describe_language("doi-IN")["default_speaker"] == "custom-dgo-voice"  # type: ignore[index]
    assert reg.describe_language("ks-IN")["model_name"] == "custom/matcha-ks"  # type: ignore[index]
    assert reg.describe_language("ks-IN")["default_speaker"] == "Male"  # type: ignore[index]
    assert custom.get_gemini_fallback_list() == [
        "gemini-custom-pro",
        "gemini-3.5-flash",
        "gemini-3.1-flash-lite",
    ]


@pytest.mark.live
def test_live_urdu_edge_tts_gateway_stream() -> None:
    provider = RegionalTTSProvider(settings=_regional_settings())
    assert provider.is_available("ur-IN") is True

    app = create_voice_app(
        runtime=VoiceGatewayRuntime(
            settings=_regional_settings(),
            speech_provider=FakeSpeechProvider(),
            llm_provider=FakeLLM(),
        ),
        settings=_regional_settings(),
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/voice/tts/stream",
            json={"text": "اس پشمینہ شال کی قیمت ۳۶۰۰۰ روپے ہے۔", "language_code": "ur-IN"},
        )
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("audio/mpeg")
        assert len(res.content) > 5_000


@pytest.mark.live
def test_live_kashmiri_matcha_tts_gateway_stream() -> None:
    provider = RegionalTTSProvider(settings=_regional_settings(kashmiri_enabled=True))
    assert provider.is_available("ks-IN") is True

    app = create_voice_app(
        runtime=VoiceGatewayRuntime(
            settings=_regional_settings(kashmiri_enabled=True),
            speech_provider=FakeSpeechProvider(),
            llm_provider=FakeLLM(),
        ),
        settings=_regional_settings(kashmiri_enabled=True),
    )
    with TestClient(app) as client:
        res = client.post(
            "/api/v1/voice/tts/stream",
            json={
                "text": "پشمینہ شالُک مۆل چھُ ₹36,000۔",
                "language_code": "ks-IN",
                "output_audio_codec": "wav",
            },
        )
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("audio/wav")
        assert res.content[:4] == b"RIFF"
        assert len(res.content) > 20_000
