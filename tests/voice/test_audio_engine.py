"""Unit and FastAPI integration tests for Phase 5 Real-Time Audio Engine & WebSocket Protocol."""

from __future__ import annotations

import asyncio
import json
import math
import struct
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.app.main import create_voice_app
from backend.app.voice.audio import (
    AudioCaptureSpec,
    AudioChunkManager,
    AudioDecoder,
    AudioProtocolError,
    VADManager,
    compute_pcm16_rms,
    encode_hlva_frame,
    pcm16_to_wav_bytes,
    resample_pcm16_linear,
    wav_bytes_to_pcm16,
)
from backend.app.voice.brain import LLMGenerationConfig, LLMProviderInterface, LLMStreamChunk
from backend.app.voice.config import VoiceSettings
from backend.app.voice.providers import (
    AudioStreamConfig,
    SpeechProviderInterface,
    StreamingSTTSession,
    StreamingTranscriptEvent,
    STTMode,
    SynthesisResult,
    TranscriptResult,
    TTSAudioFormat,
)
from backend.app.voice.providers.sarvam.language_config import build_sarvam_capabilities
from backend.app.voice.runtime import VoiceGatewayRuntime


def _sine_pcm16(freq_hz: float = 440.0, amplitude: int = 8000, samples: int = 1280, rate: int = 16000) -> bytes:
    out = bytearray()
    for i in range(samples):
        val = int(amplitude * math.sin(2 * math.pi * freq_hz * i / rate))
        out.extend(struct.pack("<h", val))
    return bytes(out)


def _silence_pcm16(samples: int = 1280) -> bytes:
    return b"\x00\x00" * samples


class FakeStreamingSTTSession(StreamingSTTSession):
    def __init__(self, scripted_turns: List[List[StreamingTranscriptEvent]]) -> None:
        self._scripted_turns = list(scripted_turns)
        self._queue: asyncio.Queue[Optional[StreamingTranscriptEvent]] = asyncio.Queue()
        self.received_chunks: List[bytes] = []
        self.updated_languages: List[Optional[str]] = []
        self.closed = False

    async def __aenter__(self) -> "FakeStreamingSTTSession":
        return self

    async def __aexit__(self, _et: Any, _exc: Any, _tb: Any) -> None:
        await self.aclose()

    async def send_audio_chunk(self, audio_bytes: bytes) -> None:
        self.received_chunks.append(audio_bytes)

    async def flush(self) -> None:
        if self._scripted_turns:
            for evt in self._scripted_turns.pop(0):
                await self._queue.put(evt)

    async def end_turn(self) -> None:
        await self.flush()

    async def update_config(
        self,
        *,
        language_code: Optional[str] = None,
        mode: Optional[STTMode] = None,
        prompt: Optional[str] = None,
    ) -> None:
        self.updated_languages.append(language_code)

    async def receive_events(self) -> AsyncIterator[StreamingTranscriptEvent]:
        while not self.closed:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    async def aclose(self) -> None:
        self.closed = True
        await self._queue.put(None)


class FakeSpeechProvider(SpeechProviderInterface):
    def __init__(
        self,
        *,
        streaming_turns: Optional[List[List[StreamingTranscriptEvent]]] = None,
        rest_transcript: str = "Pashmina shawl price",
        rest_lang: str = "en-IN",
        tts_chunk_delay_sec: float = 0.0,
    ) -> None:
        self._streaming_turns = streaming_turns or []
        self._rest_transcript = rest_transcript
        self._rest_lang = rest_lang
        self._tts_chunk_delay_sec = tts_chunk_delay_sec
        self.stt_sessions: List[FakeStreamingSTTSession] = []
        self.tts_stream_calls: List[Dict[str, Any]] = []
        self.rest_transcribe_calls: int = 0

    async def transcribe(self, audio_bytes: bytes, **_kwargs: Any) -> TranscriptResult:
        self.rest_transcribe_calls += 1
        return TranscriptResult(
            text=self._rest_transcript,
            detected_language=self._rest_lang,
            language_confidence=0.95,
        )

    def start_streaming_transcription(self, config: AudioStreamConfig) -> StreamingSTTSession:
        sess = FakeStreamingSTTSession(self._streaming_turns)
        self.stt_sessions.append(sess)
        return sess

    async def synthesize(self, text: str, *, language_code: str, **kwargs: Any) -> SynthesisResult:
        return SynthesisResult(
            audio_bytes=b"FAKEWAV",
            content_type="audio/wav",
            audio_format=TTSAudioFormat.WAV,
            sample_rate=22050,
            language_code=language_code,
            speaker=kwargs.get("speaker") or "simran_en_customer",
        )

    async def synthesize_stream(
        self,
        text: str,
        *,
        language_code: str,
        speaker: Optional[str] = None,
        audio_format: TTSAudioFormat = TTSAudioFormat.MP3,
        sample_rate: int = 22050,
        **_kwargs: Any,
    ) -> AsyncIterator[bytes]:
        self.tts_stream_calls.append(
            {"text": text, "language_code": language_code, "speaker": speaker, "format": audio_format.value}
        )
        for i in range(4):
            if self._tts_chunk_delay_sec > 0:
                await asyncio.sleep(self._tts_chunk_delay_sec)
            yield f"audio-part-{i}".encode("ascii")

    def get_supported_languages(self):
        return build_sarvam_capabilities()


class FakeLLM(LLMProviderInterface):
    def __init__(self, reply_text: str = "Heritage Ring Pashmina is ₹36,000.", delay_sec: float = 0.0) -> None:
        self._reply_text = reply_text
        self._delay_sec = delay_sec

    def get_provider_name(self) -> str:
        return "fake-llm"

    async def warmup(self) -> Dict[str, Any]:
        return {"provider": "fake-llm", "ready": True}

    async def generate_stream(
        self,
        *,
        messages: Any,
        system_instruction: str,
        tools: Any = None,
        config: Optional[LLMGenerationConfig] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        if self._delay_sec > 0:
            await asyncio.sleep(self._delay_sec)
        if cancel_event is not None and cancel_event.is_set():
            return
        yield LLMStreamChunk(event_type="text", text_delta=self._reply_text, model_used="fake-flash")
        yield LLMStreamChunk(event_type="done", model_used="fake-flash")

    async def aclose(self) -> None:
        return None


def _test_settings() -> VoiceSettings:
    return VoiceSettings(
        sarvam_api_key=SecretStr("test-sarvam-key"),
        gemini_api_key=SecretStr("test-gemini-key"),
        vad_rms_speech_threshold=600.0,
        vad_barge_in_consecutive_frames=2,
        enable_regional_tts_fallback=False,
    )


def test_audio_protocol_encoding_decoding_wav_and_resampling() -> None:
    pcm = _sine_pcm16(amplitude=6000, samples=1280)
    frame = encode_hlva_frame(pcm, seq=7, sample_rate=16000)
    assert len(frame) == 16 + len(pcm)

    decoder = AudioDecoder(AudioCaptureSpec(sample_rate=16000, binary_framing="hlva_v1"))
    decoded = decoder.decode_binary_frame(frame)
    assert decoded.seq == 7
    assert decoded.sample_rate == 16000
    assert decoded.pcm_bytes == pcm
    assert decoded.duration_ms == pytest.approx(80.0, rel=0.01)

    # Reject missing magic header when hlva_v1 is negotiated
    with pytest.raises(AudioProtocolError) as exc_info:
        decoder.decode_binary_frame(pcm)
    assert exc_info.value.code == "invalid_frame_magic"

    # Reject unaligned odd-byte PCM
    with pytest.raises(AudioProtocolError):
        encode_hlva_frame(b"\x00\x01\x02", seq=1, sample_rate=16000)

    # WAV roundtrip + linear resampling 48k -> 16k
    wav_bytes = pcm16_to_wav_bytes(pcm, sample_rate=16000)
    extracted, sr, ch = wav_bytes_to_pcm16(wav_bytes)
    assert extracted == pcm and sr == 16000 and ch == 1

    pcm_48k = _sine_pcm16(samples=4800, rate=48000)
    pcm_16k = resample_pcm16_linear(pcm_48k, 48000, 16000)
    assert len(pcm_16k) == 1600 * 2


def test_vad_manager_barge_in_and_silence_eot() -> None:
    vad = VADManager(rms_speech_threshold=600.0, barge_in_consecutive_frames=2, silence_eot_ms=200.0)
    speech = _sine_pcm16(amplitude=6000, samples=1280)
    silence = _silence_pcm16(samples=1280)

    assert compute_pcm16_rms(speech) > 3000.0
    assert compute_pcm16_rms(silence) == 0.0

    # Frame 1 while assistant speaking -> does not trigger barge-in yet (debounce=2)
    d1 = vad.process_frame(speech, duration_ms=80.0, assistant_is_speaking=True)
    assert d1.barge_in_triggered is False

    # Frame 2 consecutive speech while assistant speaking -> triggers barge-in!
    d2 = vad.process_frame(speech, duration_ms=80.0, assistant_is_speaking=True)
    assert d2.barge_in_triggered is True
    assert d2.speech_active is True

    # 3 silent frames (240ms > 200ms) -> triggers silence EOT
    assert vad.process_frame(silence, duration_ms=80.0, assistant_is_speaking=False).silence_eot_triggered is False
    assert vad.process_frame(silence, duration_ms=80.0, assistant_is_speaking=False).silence_eot_triggered is False
    assert vad.process_frame(silence, duration_ms=80.0, assistant_is_speaking=False).silence_eot_triggered is True


def test_rest_voice_routes_health_languages_and_tts_proxy() -> None:
    speech = FakeSpeechProvider()
    llm = FakeLLM()
    runtime = VoiceGatewayRuntime(settings=_test_settings(), speech_provider=speech, llm_provider=llm)
    app = create_voice_app(runtime=runtime, settings=_test_settings())

    with TestClient(app) as client:
        health = client.get("/api/v1/voice/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["sarvam_configured"] is True

        langs = client.get("/api/v1/voice/languages?priority_only=true")
        assert langs.status_code == 200
        codes = [l["language_code"] for l in langs.json()["languages"]]
        assert codes == ["ks-IN", "ur-IN", "doi-IN", "pa-IN", "hi-IN", "en-IN"]

        # Sarvam-supported language streams audio via proxy
        tts_ok = client.post(
            "/api/v1/voice/tts/stream",
            json={"text": "नमस्ते", "language_code": "hi-IN"},
        )
        assert tts_ok.status_code == 200
        assert tts_ok.content == b"audio-part-0audio-part-1audio-part-2audio-part-3"

        # Dogri / Kashmiri / Urdu return 422 instructing client to use Web Speech API fallback
        tts_ur = client.post(
            "/api/v1/voice/tts/stream",
            json={"text": "السلام علیکم", "language_code": "ur-IN"},
        )
        assert tts_ur.status_code == 422

        # REST transcribe endpoint
        wav_data = pcm16_to_wav_bytes(_sine_pcm16())
        stt_res = client.post(
            "/api/v1/voice/transcribe",
            files={"file": ("clip.wav", wav_data, "audio/wav")},
            data={"language_code": "auto", "mode": "transcribe"},
        )
        assert stt_res.status_code == 200
        assert stt_res.json()["text"] == "Pashmina shawl price"


def test_websocket_streaming_multi_turn_and_language_change_to_native_fallback() -> None:
    turns = [
        [
            StreamingTranscriptEvent(
                event_type="transcript.partial",
                text="Pashmina",
                detected_language="en-IN",
            ),
            StreamingTranscriptEvent(
                event_type="transcript.final",
                text="Tell me Pashmina shawl price",
                detected_language="en-IN",
                language_confidence=0.96,
                is_final=True,
            ),
        ],
        [
            StreamingTranscriptEvent(
                event_type="transcript.final",
                text="پشمینہ شال کی قیمت کیا ہے",
                detected_language="ur-IN",
                language_confidence=0.94,
                is_final=True,
            ),
        ],
    ]
    speech = FakeSpeechProvider(streaming_turns=turns)
    llm = FakeLLM(reply_text="Heritage Ring Pashmina is ₹36,000.")
    runtime = VoiceGatewayRuntime(settings=_test_settings(), speech_provider=speech, llm_provider=llm)
    app = create_voice_app(runtime=runtime, settings=_test_settings())

    pcm = _sine_pcm16(amplitude=4000, samples=1280)

    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/voice/ws") as ws:
            ws.send_json({"type": "session.start", "preferred_language": "en-IN", "sample_rate": 16000})
            ready = ws.receive_json()
            assert ready["type"] == "session.ready"
            assert ready["tts_mode"] == "sarvam"
            session_id = ready["session_id"]

            # Turn 1: binary HLVA frame + audio.end -> Sarvam streaming STT + Sarvam TTS chunks
            ws.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws.send_json({"type": "audio.end"})

            t1_events = []
            while True:
                evt = ws.receive_json()
                t1_events.append(evt)
                if evt["type"] == "assistant.audio.complete":
                    break

            types_t1 = [e["type"] for e in t1_events]
            assert "transcript.partial" in types_t1
            assert "transcript.final" in types_t1
            assert "assistant.text" in types_t1
            audio_chunks = [e for e in t1_events if e["type"] == "assistant.audio.chunk"]
            assert len(audio_chunks) == 4
            assert all(c["session_id"] == session_id for c in audio_chunks)
            assert len({c["response_id"] for c in audio_chunks}) == 1
            assert [c["seq"] for c in audio_chunks] == [0, 1, 2, 3]

            # Switch mid-conversation to Urdu -> routes to native_fallback (0 Sarvam TTS calls)
            ws.send_json({"type": "language.change", "preferred_language": "ur-IN"})
            switched = ws.receive_json()
            assert switched["type"] == "session.ready"
            assert switched["active_language"] == "ur-IN"
            assert switched["tts_mode"] == "native_fallback"
            assert switched["sarvam_tts_supported"] is False

            # Turn 2: binary HLVA frame + audio.end -> verifies multi-turn reset works cleanly
            ws.send_bytes(encode_hlva_frame(pcm, seq=1, sample_rate=16000))
            ws.send_json({"type": "audio.end"})

            t2_events = []
            while True:
                evt = ws.receive_json()
                t2_events.append(evt)
                if evt["type"] == "assistant.audio.complete":
                    break

            final_text_evt = [e for e in t2_events if e["type"] == "assistant.text" and e["is_final"]][-1]
            assert final_text_evt["tts_mode"] == "native_fallback"
            assert final_text_evt["language_code"] == "ur-IN"
            assert [e for e in t2_events if e["type"] == "assistant.audio.chunk"] == []
            # Only Turn 1 invoked Sarvam TTS streaming
            assert len(speech.tts_stream_calls) == 1

            ws.send_json({"type": "session.end"})


def test_websocket_barge_in_cancels_response_and_blocks_stale_audio() -> None:
    turns = [
        [
            StreamingTranscriptEvent(
                event_type="transcript.final",
                text="Explain Pashmina weaving in detail",
                detected_language="en-IN",
                is_final=True,
            ),
        ],
        [
            StreamingTranscriptEvent(
                event_type="transcript.final",
                text="Show price only",
                detected_language="en-IN",
                is_final=True,
            ),
        ],
    ]
    # Slow TTS chunks simulate active assistant speech when user interrupts
    speech = FakeSpeechProvider(streaming_turns=turns, tts_chunk_delay_sec=0.08)
    llm = FakeLLM(reply_text="Pashmina fleece comes from Changthangi goats in Ladakh.")
    runtime = VoiceGatewayRuntime(settings=_test_settings(), speech_provider=speech, llm_provider=llm)
    app = create_voice_app(runtime=runtime, settings=_test_settings())

    pcm = _sine_pcm16(amplitude=5000, samples=1280)

    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/voice/ws") as ws:
            ws.send_json({"type": "session.start", "preferred_language": "en-IN"})
            ws.receive_json()

            # Start Turn 1
            ws.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws.send_json({"type": "audio.end"})

            first_resp_id = None
            while True:
                evt = ws.receive_json()
                if evt.get("response_id"):
                    first_resp_id = evt["response_id"]
                if evt["type"] == "assistant.audio.chunk":
                    # User speaks loud audio (2 consecutive frames) OR cancels mid-playback -> barge-in!
                    ws.send_json({"type": "conversation.cancel", "response_id": first_resp_id, "reason": "barge_in"})
                    break

            # Expect assistant.interrupted for first_resp_id and NO audio.complete for first_resp_id
            interrupted_evt = None
            for _ in range(10):
                evt = ws.receive_json()
                if evt["type"] == "assistant.audio.chunk":
                    assert evt["response_id"] != first_resp_id, "Stale audio leaked after cancel!"
                if evt["type"] == "assistant.interrupted":
                    interrupted_evt = evt
                    break
            assert interrupted_evt is not None
            assert interrupted_evt["response_id"] == first_resp_id

            # Accept new user audio immediately after interruption
            ws.send_bytes(encode_hlva_frame(pcm, seq=1, sample_rate=16000))
            ws.send_json({"type": "audio.end"})

            turn2_events = []
            while True:
                evt = ws.receive_json()
                turn2_events.append(evt)
                if evt["type"] == "assistant.audio.complete":
                    break

            assert all(e.get("response_id") != first_resp_id for e in turn2_events)


def test_websocket_rest_stt_fallback_and_protocol_error_recovery() -> None:
    # Streaming STT returns no events -> audio.end automatically falls back to REST transcribe()
    speech = FakeSpeechProvider(streaming_turns=[[]], rest_transcript="Walnut chest price", rest_lang="en-IN")
    llm = FakeLLM(reply_text="The walnut chest is ₹48,500.")
    runtime = VoiceGatewayRuntime(settings=_test_settings(), speech_provider=speech, llm_provider=llm)
    app = create_voice_app(runtime=runtime, settings=_test_settings())

    pcm = _sine_pcm16(amplitude=3500, samples=1280)

    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/voice/ws") as ws:
            # Invalid binary before session.start -> recoverable assistant.error
            ws.send_bytes(b"BAD")
            err1 = ws.receive_json()
            assert err1["type"] == "assistant.error"
            assert err1["code"] == "session_not_started"

            ws.send_json({"type": "session.start", "preferred_language": "en-IN"})
            ws.receive_json()

            # Invalid JSON schema -> recoverable assistant.error
            ws.send_text("not-valid-json")
            err2 = ws.receive_json()
            assert err2["type"] == "assistant.error"
            assert err2["code"] == "invalid_event_schema"

            # Malformed binary frame -> recoverable assistant.error
            ws.send_bytes(b"NO_MAGIC_HEADER_123456")
            err3 = ws.receive_json()
            assert err3["type"] == "assistant.error"
            assert err3["code"] == "invalid_frame_magic"

            # Valid audio + audio.end -> REST fallback transcribes cleanly
            ws.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws.send_json({"type": "audio.end"})

            events = []
            while True:
                evt = ws.receive_json()
                events.append(evt)
                if evt["type"] == "assistant.audio.complete":
                    break

            final_stt = next(e for e in events if e["type"] == "transcript.final")
            assert final_stt["text"] == "Walnut chest price"
            assert speech.rest_transcribe_calls == 1


def test_tts_linear16_odd_byte_alignment_rest_fallback_and_cross_lang_speaker() -> None:
    import base64
    from backend.app.voice.providers.sarvam.exceptions import SarvamStreamError
    from backend.app.voice.services.language_manager import LanguageManager, SessionLanguageState

    # 1. Cross-language speaker override should never poison another language turn
    lm = LanguageManager()
    state = SessionLanguageState(
        session_id="s_cross",
        preferred_language="auto",
        preferred_speaker="kavya_hi_conversational",
    )
    res_pa = lm.resolve_turn_language(
        state,
        "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਪਸ਼ਮੀਨਾ ਸ਼ਾਲ ਦਿਖਾਓ।",
        stt_detected_language="pa-IN",
    )
    assert res_pa.response_language == "pa-IN"
    assert res_pa.tts_plan.sarvam_speaker == "anand_pa_conversation"

    # 2. Odd-byte LINEAR16 streaming chunks align seamlessly, and empty/failing stream falls back to REST
    class EdgeTTSSpeechProvider(FakeSpeechProvider):
        def __init__(self) -> None:
            super().__init__(
                streaming_turns=[
                    [StreamingTranscriptEvent(event_type="transcript.final", text="Hi", detected_language="hi-IN", is_final=True)],
                    [StreamingTranscriptEvent(event_type="transcript.final", text="Second", detected_language="hi-IN", is_final=True)],
                ]
            )
            self.turn_idx = 0
            self.rest_synth_calls = 0

        async def synthesize_stream(self, text: str, **kwargs: Any):
            self.turn_idx += 1
            if self.turn_idx == 1:
                # Odd byte chunk splits: 3 + 5 = 8 bytes (must align every emitted chunk to even length)
                yield b"\x01\x02\x03"
                yield b"\x04\x05\x06\x07\x08"
                return
            raise SarvamStreamError("Simulated temporary stream drop", is_retryable=True)

        async def synthesize(self, text: str, *, language_code: str, **kwargs: Any) -> SynthesisResult:
            self.rest_synth_calls += 1
            return SynthesisResult(
                audio_bytes=b"\x11\x22\x33\x44",
                content_type="audio/pcm",
                audio_format=TTSAudioFormat.LINEAR16,
                sample_rate=22050,
                language_code=language_code,
                speaker=kwargs.get("speaker") or "kavya_hi_conversational",
            )

    speech = EdgeTTSSpeechProvider()
    llm = FakeLLM(reply_text="नमस्ते, शॉल तैयार है।")
    runtime = VoiceGatewayRuntime(settings=_test_settings(), speech_provider=speech, llm_provider=llm)
    app = create_voice_app(runtime=runtime, settings=_test_settings())
    pcm = _sine_pcm16(amplitude=4000, samples=1280)

    with TestClient(app) as client:
        with client.websocket_connect("/api/v1/voice/ws") as ws:
            ws.send_json(
                {
                    "type": "session.start",
                    "preferred_language": "hi-IN",
                    "tts_codec": "linear16",
                    "tts_sample_rate": 22050,
                }
            )
            ws.receive_json()

            # Turn 1: odd-byte chunks re-aligned cleanly
            ws.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws.send_json({"type": "audio.end"})
            t1 = []
            while True:
                ev = ws.receive_json()
                t1.append(ev)
                if ev["type"] == "assistant.audio.complete":
                    break
            t1_audio = [base64.b64decode(e["audio_b64"]) for e in t1 if e["type"] == "assistant.audio.chunk"]
            assert len(t1_audio) == 2
            assert all(len(c) % 2 == 0 for c in t1_audio)
            assert b"".join(t1_audio) == b"\x01\x02\x03\x04\x05\x06\x07\x08"

            # Turn 2: streaming raises -> REST synthesize() rescues without losing audio
            ws.send_bytes(encode_hlva_frame(pcm, seq=1, sample_rate=16000))
            ws.send_json({"type": "audio.end"})
            t2 = []
            while True:
                ev = ws.receive_json()
                t2.append(ev)
                if ev["type"] == "assistant.audio.complete":
                    break
            t2_audio = [base64.b64decode(e["audio_b64"]) for e in t2 if e["type"] == "assistant.audio.chunk"]
            assert speech.rest_synth_calls == 1
            assert b"".join(t2_audio) == b"\x11\x22\x33\x44"
            complete_t2 = next(e for e in t2 if e["type"] == "assistant.audio.complete")
            assert complete_t2["tts_mode"] == "sarvam"


@pytest.mark.asyncio
async def test_stt_60s_inactivity_error_closes_silently_without_ui_error_banner() -> None:
    from backend.app.voice.audio.audio_stream_manager import VoiceSessionHandler
    from backend.app.voice.providers.sarvam.exceptions import SarvamStreamError

    class IdleDropSTTSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def aclose(self):
            return None

        async def send_audio_chunk(self, audio_bytes: bytes) -> None:
            return None

        async def flush(self) -> None:
            return None

        async def end_turn(self) -> None:
            return None

        async def ping(self) -> None:
            return None

        async def receive_events(self):
            if False:
                yield None
            raise SarvamStreamError("No audio received for 60s.", status_code=400)

    emitted: list[Any] = []
    runtime = VoiceGatewayRuntime(
        settings=_test_settings(),
        speech_provider=FakeSpeechProvider(),
        llm_provider=FakeLLM(),
    )

    async def _collect(evt: Any) -> None:
        emitted.append(evt)

    handler = VoiceSessionHandler(
        speech_provider=runtime.speech_provider,
        conversation_manager=runtime.conversation_manager,
        send_event=_collect,
        settings=_test_settings(),
    )
    session = IdleDropSTTSession()
    handler._stt_session = session  # type: ignore[assignment]
    handler._awaiting_final_transcript = False
    await handler._stt_receiver_loop(session)  # type: ignore[arg-type]

    assert handler._stt_session is None
    assert not [e for e in emitted if getattr(e, "type", None) == "assistant.error"]
    await handler.aclose(purge_memory=True)


@pytest.mark.asyncio
async def test_stt_network_dns_failure_emits_clean_recoverable_ui_error() -> None:
    from backend.app.voice.audio.audio_stream_manager import VoiceSessionHandler
    from backend.app.voice.providers.sarvam.exceptions import SarvamNetworkError

    class FailingDnsSpeech(FakeSpeechProvider):
        async def transcribe(self, *_args: Any, **_kwargs: Any):
            raise SarvamNetworkError("Failed to connect to Sarvam API: [Errno 11001] getaddrinfo failed")

    emitted: list[Any] = []
    runtime = VoiceGatewayRuntime(
        settings=_test_settings(),
        speech_provider=FailingDnsSpeech(),
        llm_provider=FakeLLM(),
    )

    async def _collect(evt: Any) -> None:
        emitted.append(evt)

    handler = VoiceSessionHandler(
        speech_provider=runtime.speech_provider,
        conversation_manager=runtime.conversation_manager,
        send_event=_collect,
        settings=_test_settings(),
    )
    handler._chunk_mgr.append_chunk(_sine_pcm16(samples=2560))
    handler._awaiting_final_transcript = True
    await handler._finalize_turn(turn_id="turn_dns_1", auto_eot=False)

    err_evts = [e for e in emitted if getattr(e, "type", None) == "assistant.error"]
    assert len(err_evts) == 1
    assert err_evts[0].code == "sarvam_network_error"
    assert err_evts[0].recoverable is True
    assert "11001" not in err_evts[0].message
    assert "Sarvam" not in err_evts[0].message
    assert "internet or DNS" in err_evts[0].message
    await handler.aclose(purge_memory=True)
