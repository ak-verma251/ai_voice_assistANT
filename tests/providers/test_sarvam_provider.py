"""Unit and contract tests for Phase 2 Sarvam AI provider (`saaras:v4` & `bulbul:v4-flash`)."""

from __future__ import annotations

import base64
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, List
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr
from sarvamai.errors import BadRequestError, TooManyRequestsError, UnauthorizedError
from sarvamai.types import (
    AudioOutput,
    AudioOutputData,
    ErrorResponse,
    ErrorResponseData,
    EventResponse,
    EventResponseData,
    RealtimeError,
    RealtimeSessionBegin,
    RealtimeSessionEnd,
    RealtimeTranscriptFinal,
    RealtimeTranscriptPartial,
    RealtimeVadSpeechEnd,
    RealtimeVadSpeechStart,
)

from backend.app.voice.config import VoiceSettings
from backend.app.voice.providers import (
    AudioStreamConfig,
    SpeechProviderInterface,
    STTMode,
    TTSAudioFormat,
)
from backend.app.voice.providers.sarvam import (
    SarvamAuthenticationError,
    SarvamBadRequestError,
    SarvamConfigurationError,
    SarvamRateLimitError,
    SarvamSpeechProvider,
    SarvamStreamError,
    SarvamUnsupportedLanguageError,
)
from backend.app.voice.providers.sarvam.exceptions import scrub_secret
from backend.app.voice.providers.sarvam.language_config import (
    SAARAS_V4_LANGUAGE_META,
    to_sarvam_stt_language_code,
    validate_keyterms,
)


def _make_settings(**overrides: Any) -> VoiceSettings:
    defaults = {
        "sarvam_api_key": SecretStr("test-sarvam-key-123456"),
        "sarvam_max_retries": 2,
        "sarvam_retry_base_delay_sec": 0.05,
        "sarvam_rest_timeout_sec": 5.0,
        "sarvam_stream_connect_timeout_sec": 5.0,
    }
    defaults.update(overrides)
    return VoiceSettings(**defaults)


def test_provider_implements_speech_provider_interface() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())
    assert isinstance(provider, SpeechProviderInterface)
    for method_name in (
        "transcribe",
        "start_streaming_transcription",
        "synthesize",
        "synthesize_stream",
        "get_supported_languages",
    ):
        assert callable(getattr(provider, method_name))


def test_missing_or_placeholder_api_key_raises_configuration_error() -> None:
    for bad_key in (None, SecretStr(""), SecretStr("SARVAM_API_KEY"), SecretStr("YOUR_API_KEY")):
        provider = SarvamSpeechProvider(settings=_make_settings(sarvam_api_key=bad_key))
        with pytest.raises(SarvamConfigurationError):
            provider.client_manager.get_auth_headers()


def test_secret_scrubbing_and_settings_repr_hide_api_key() -> None:
    secret_val = "sk_live_secret_value_999999"
    settings = _make_settings(sarvam_api_key=SecretStr(secret_val))
    assert secret_val not in repr(settings)
    assert secret_val not in scrub_secret(f"Request failed with {secret_val}", secret_val)


def test_supported_languages_matrix_priority_and_tts_boundaries() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())
    caps = provider.get_supported_languages()

    assert caps.provider_name == "sarvam"
    assert caps.stt_model == "saaras:v4"
    assert caps.tts_model == "bulbul:v4-flash"
    assert len(caps.languages) == len(SAARAS_V4_LANGUAGE_META) == 23

    # Priority STT + TTS supported languages
    for code in ("hi-IN", "pa-IN", "en-IN"):
        assert caps.languages[code].stt_supported is True
        assert caps.languages[code].tts_supported is True
        assert caps.languages[code].default_tts_speaker is not None

    # Priority languages supported by Saaras v4 STT but NOT Bulbul v4 Flash TTS
    for code in ("doi-IN", "ks-IN", "ur-IN"):
        assert caps.languages[code].stt_supported is True
        assert caps.languages[code].translation_supported is True
        assert caps.languages[code].tts_supported is False
        assert caps.languages[code].default_tts_speaker is None


def test_language_and_keyterm_normalization() -> None:
    assert to_sarvam_stt_language_code("auto", for_realtime_ws=False) == "unknown"
    assert to_sarvam_stt_language_code("auto", for_realtime_ws=True) == "auto"
    assert to_sarvam_stt_language_code("od-IN", for_realtime_ws=False) == "od-IN"
    assert to_sarvam_stt_language_code("od-IN", for_realtime_ws=True) == "or-IN"
    assert to_sarvam_stt_language_code("hi", for_realtime_ws=False) == "hi-IN"

    terms = [f"term_{i}_" + ("x" * 80) for i in range(60)]
    validated = validate_keyterms(terms)
    assert validated is not None
    assert len(validated) == 50
    assert all(len(t) <= 64 for t in validated)


@pytest.mark.asyncio
async def test_stt_rest_modes_language_preservation_and_retries() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings(sarvam_max_retries=1))
    recorded_calls: List[dict[str, Any]] = []

    async def fake_transcribe(**kwargs: Any) -> Any:
        recorded_calls.append(kwargs)
        if len(recorded_calls) == 1:
            raise TooManyRequestsError(headers={}, body={"error": "rate_limited"})
        return SimpleNamespace(
            request_id="req_stt_1",
            transcript="मुझे पश्मीना शॉल दिखाओ",
            language_code="hi-IN",
            language_probability=0.97,
            words=[SimpleNamespace(text="मुझे", start=0.1, end=0.4)],
        )

    fake_sdk = SimpleNamespace(speech_to_text=SimpleNamespace(transcribe=fake_transcribe))
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    result = await provider.transcribe(
        b"RIFF....WAVEfmt ",
        language_code="auto",
        mode=STTMode.CODEMIX,
        with_timestamps=True,
    )

    assert len(recorded_calls) == 2
    assert recorded_calls[1]["model"] == "saaras:v4"
    assert recorded_calls[1]["mode"] == "codemix"
    assert recorded_calls[1]["language_code"] == "unknown"
    assert recorded_calls[1]["timestamp_granularity"] == "word"
    assert isinstance(recorded_calls[1]["keyterms"], list)
    assert result.text == "मुझे पश्मीना शॉल दिखाओ"
    assert result.detected_language == "hi-IN"
    assert result.language_confidence == 0.97
    assert result.segments[0].text == "मुझे"


@pytest.mark.asyncio
async def test_stt_rest_auth_error_does_not_retry() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings(sarvam_max_retries=3))
    calls = 0

    async def fake_transcribe(**_kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        raise UnauthorizedError(headers={}, body={"message": "invalid api key"})

    fake_sdk = SimpleNamespace(speech_to_text=SimpleNamespace(transcribe=fake_transcribe))
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    with pytest.raises(SarvamAuthenticationError):
        await provider.transcribe(b"audio-bytes", language_code="hi-IN")
    assert calls == 1


@pytest.mark.asyncio
async def test_stt_rest_rejects_empty_audio() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())
    with pytest.raises(SarvamBadRequestError):
        await provider.transcribe(b"")


@pytest.mark.asyncio
async def test_stt_realtime_streaming_chunks_events_and_language_switch() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())
    sent_audio_frames: List[str] = []
    sent_updates: List[Any] = []
    flushed = False
    ended = False
    connect_kwargs_captured: dict[str, Any] = {}

    class FakeRealtimeSocket:
        async def send_realtime_audio_input(self, msg: Any) -> None:
            sent_audio_frames.append(msg.audio)

        async def send_realtime_flush(self, _msg: Any) -> None:
            nonlocal flushed
            flushed = True

        async def send_realtime_config_update(self, msg: Any) -> None:
            sent_updates.append(msg)

        async def send_realtime_end(self, _msg: Any) -> None:
            nonlocal ended
            ended = True

        def __aiter__(self):
            events = [
                RealtimeSessionBegin(request_id="ws_req_1"),
                RealtimeVadSpeechStart(utterance_idx=0),
                RealtimeTranscriptPartial(utterance_idx=0, text="Pashmina", language="or-IN"),
                RealtimeTranscriptFinal(
                    utterance_idx=0,
                    text="Pashmina shawl price",
                    language="or-IN",
                    language_confidence=0.92,
                ),
                RealtimeVadSpeechEnd(utterance_idx=0),
                RealtimeSessionEnd(request_id="ws_req_1"),
            ]

            async def _gen():
                for evt in events:
                    yield evt

            return _gen()

    @asynccontextmanager
    async def fake_connect(**kwargs: Any):
        connect_kwargs_captured.update(kwargs)
        yield FakeRealtimeSocket()

    fake_sdk = SimpleNamespace(
        speech_to_text_realtime_streaming=SimpleNamespace(connect=fake_connect)
    )
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    cfg = AudioStreamConfig(
        language_code="auto",
        mode=STTMode.TRANSCRIBE,
        sample_rate=16000,
        encoding="linear16",
        stream_type="fast",
    )
    async with provider.start_streaming_transcription(cfg) as session:
        # 35,000-byte chunk must be split into <= 16,000-byte frames (16000 + 16000 + 3000)
        await session.send_audio_chunk(b"\x01\x02" * 17_500)
        await session.update_config(language_code="doi-IN", mode=STTMode.CODEMIX)
        await session.flush()

        received = [evt async for evt in session.receive_events()]

    assert connect_kwargs_captured["model"] == "saaras:v4"
    assert connect_kwargs_captured["language_code"] == "auto"
    assert json.loads(connect_kwargs_captured["keyterms"])[0] == "HunarLink"
    assert len(sent_audio_frames) == 3
    assert [len(base64.b64decode(f)) for f in sent_audio_frames] == [16000, 16000, 3000]
    assert flushed is True
    assert ended is True
    assert sent_updates[0].language_code == "doi-IN"
    assert sent_updates[0].mode == "codemix"

    final_evt = next(e for e in received if e.event_type == "transcript.final")
    # Odia realtime code `or-IN` normalizes back to canonical `od-IN`
    assert final_evt.detected_language == "od-IN"
    assert final_evt.text == "Pashmina shawl price"
    assert final_evt.is_final is True


@pytest.mark.asyncio
async def test_stt_realtime_fatal_error_maps_to_typed_exception() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())

    class FakeErrorSocket:
        async def send_realtime_end(self, _msg: Any) -> None:
            return None

        def __aiter__(self):
            async def _gen():
                yield RealtimeError(
                    code="invalid_subscription_key",
                    is_fatal=True,
                    message="Bad key",
                    status_code=401,
                )

            return _gen()

    @asynccontextmanager
    async def fake_connect(**_kwargs: Any):
        yield FakeErrorSocket()

    fake_sdk = SimpleNamespace(
        speech_to_text_realtime_streaming=SimpleNamespace(connect=fake_connect)
    )
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    async with provider.start_streaming_transcription(AudioStreamConfig()) as session:
        with pytest.raises(SarvamAuthenticationError):
            async for _ in session.receive_events():
                pass


@pytest.mark.asyncio
async def test_tts_rejects_unsupported_languages_without_api_call() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())
    mock_get_sdk = AsyncMock()
    provider.client_manager.get_sdk_client = mock_get_sdk  # type: ignore[method-assign]

    for lang in ("doi-IN", "ks-IN", "ur-IN"):
        with pytest.raises(SarvamUnsupportedLanguageError):
            await provider.synthesize("Hello", language_code=lang)
        with pytest.raises(SarvamUnsupportedLanguageError):
            async for _ in provider.synthesize_stream("Hello", language_code=lang):
                pass

    mock_get_sdk.assert_not_awaited()


@pytest.mark.asyncio
async def test_tts_validates_speaker_and_parameters() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())

    # Legacy bulbul:v3 single-token speaker rejected for bulbul:v4-flash
    with pytest.raises(SarvamBadRequestError):
        await provider.synthesize("Namaste", language_code="hi-IN", speaker="shubh")

    # Opus disallowed at 22050 Hz
    with pytest.raises(SarvamBadRequestError):
        async for _ in provider.synthesize_stream(
            "Namaste",
            language_code="hi-IN",
            audio_format=TTSAudioFormat.OPUS,
            sample_rate=22050,
        ):
            pass

    # Invalid pace
    with pytest.raises(SarvamBadRequestError):
        await provider.synthesize("Namaste", language_code="hi-IN", pace=3.0)


@pytest.mark.asyncio
async def test_tts_stream_yields_progressive_chunks_and_resolves_punjabi_speaker() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings(sarvam_max_retries=1))
    captured_kwargs: List[dict[str, Any]] = []

    async def fake_convert_stream(**kwargs: Any):
        captured_kwargs.append(kwargs)
        if len(captured_kwargs) == 1:
            raise httpx.ConnectError("transient connect issue")
        yield b"chunk1-"
        yield b"chunk2"

    fake_sdk = SimpleNamespace(text_to_speech=SimpleNamespace(convert_stream=fake_convert_stream))
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    chunks = [
        chunk
        async for chunk in provider.synthesize_stream(
            "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਹੁਨਰਲਿੰਕ ਵਿੱਚ ਤੁਹਾਡਾ ਸੁਆਗਤ ਹੈ।",
            language_code="pa-IN",
            audio_format=TTSAudioFormat.MP3,
        )
    ]

    assert chunks == [b"chunk1-", b"chunk2"]
    assert len(captured_kwargs) == 2
    assert captured_kwargs[1]["model"] == "bulbul:v4-flash"
    assert captured_kwargs[1]["language_code"] == "pa-IN"
    assert captured_kwargs[1]["speaker"] == "anand_pa_conversation"
    assert captured_kwargs[1]["output_audio_codec"] == "mp3"


@pytest.mark.asyncio
async def test_tts_rest_and_ws_stream() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())
    sample_audio = base64.b64encode(b"RIFF_WAV_DATA").decode("ascii")

    async def fake_convert(**kwargs: Any) -> Any:
        assert kwargs["model"] == "bulbul:v4-flash"
        assert kwargs["speaker"] == "simran_en_customer"
        assert kwargs["language_code"] == "en-IN"
        return SimpleNamespace(request_id="tts_1", audios=[sample_audio])

    class FakeTTSSocket:
        def __init__(self) -> None:
            self.configured = False
            self.texts: List[str] = []
            self.flushed = False

        async def configure(self, **kwargs: Any) -> None:
            self.configured = True
            assert kwargs["target_language_code"] == "hi-IN"
            assert kwargs["speaker"] == "kavya_hi_conversational"

        async def convert(self, text: str) -> None:
            self.texts.append(text)

        async def flush(self) -> None:
            self.flushed = True

        def __aiter__(self):
            payload = base64.b64encode(b"MP3FRAME").decode("ascii")

            async def _gen():
                yield AudioOutput(data=AudioOutputData(content_type="audio/mpeg", audio=payload))
                yield EventResponse(data=EventResponseData(event_type="final"))

            return _gen()

    @asynccontextmanager
    async def fake_tts_ws_connect(**kwargs: Any):
        assert kwargs["model"] == "bulbul:v4-flash"
        yield FakeTTSSocket()

    fake_sdk = SimpleNamespace(
        text_to_speech=SimpleNamespace(convert=fake_convert),
        text_to_speech_streaming=SimpleNamespace(connect=fake_tts_ws_connect),
    )
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    rest_res = await provider.synthesize("Welcome to HunarLink", language_code="en-IN")
    assert rest_res.audio_bytes == b"RIFF_WAV_DATA"
    assert rest_res.speaker == "simran_en_customer"

    async with provider.tts_client.connect_ws_stream(language_code="hi-IN") as ws:
        await ws.send_text("नमस्ते")
        await ws.flush()
        ws_bytes = [chunk async for chunk in ws.iter_audio_chunks()]

    assert ws_bytes == [b"MP3FRAME"]


@pytest.mark.asyncio
async def test_tts_ws_stream_error_message_raises() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())

    class FakeErrTTSSocket:
        async def configure(self, **_kwargs: Any) -> None:
            return None

        def __aiter__(self):
            async def _gen():
                yield ErrorResponse(data=ErrorResponseData(message="invalid speaker", code=400))

            return _gen()

    @asynccontextmanager
    async def fake_tts_ws_connect(**_kwargs: Any):
        yield FakeErrTTSSocket()

    fake_sdk = SimpleNamespace(
        text_to_speech_streaming=SimpleNamespace(connect=fake_tts_ws_connect)
    )
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    async with provider.tts_client.connect_ws_stream(language_code="hi-IN") as ws:
        with pytest.raises(SarvamStreamError):
            async for _ in ws.iter_audio_chunks():
                pass


@pytest.mark.asyncio
async def test_bad_request_sdk_error_maps_without_retry() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings(sarvam_max_retries=2))
    calls = 0

    async def fake_convert(**_kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        raise BadRequestError(headers={}, body={"message": "invalid speaker"})

    fake_sdk = SimpleNamespace(text_to_speech=SimpleNamespace(convert=fake_convert))
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    with pytest.raises(SarvamBadRequestError):
        await provider.synthesize("Namaste", language_code="hi-IN")
    assert calls == 1


@pytest.mark.asyncio
async def test_rate_limit_exhausted_raises_sarvam_rate_limit_error() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings(sarvam_max_retries=1))
    calls = 0

    async def fake_transcribe(**_kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        raise TooManyRequestsError(headers={}, body={"message": "quota exceeded"})

    fake_sdk = SimpleNamespace(speech_to_text=SimpleNamespace(transcribe=fake_transcribe))
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    with pytest.raises(SarvamRateLimitError):
        await provider.transcribe(b"wavbytes")
    assert calls == 2


@pytest.mark.asyncio
async def test_early_break_from_streaming_generators_does_not_wrap_generator_exit() -> None:
    provider = SarvamSpeechProvider(settings=_make_settings())

    class FakeEarlyExitSocket:
        async def send_realtime_end(self, _msg: Any) -> None:
            return None

        def __aiter__(self):
            async def _gen():
                yield RealtimeTranscriptPartial(utterance_idx=0, text="one", language="hi-IN")
                yield RealtimeTranscriptFinal(utterance_idx=0, text="one two", language="hi-IN")

            return _gen()

    @asynccontextmanager
    async def fake_connect(**_kwargs: Any):
        yield FakeEarlyExitSocket()

    async def fake_convert_stream(**_kwargs: Any):
        yield b"part1"
        yield b"part2"

    fake_sdk = SimpleNamespace(
        speech_to_text_realtime_streaming=SimpleNamespace(connect=fake_connect),
        text_to_speech=SimpleNamespace(convert_stream=fake_convert_stream),
    )
    provider.client_manager.get_sdk_client = AsyncMock(return_value=fake_sdk)  # type: ignore[method-assign]

    async with provider.start_streaming_transcription(AudioStreamConfig()) as session:
        async for evt in session.receive_events():
            if evt.event_type == "transcript.partial":
                break

    stream_gen = provider.synthesize_stream("नमस्ते", language_code="hi-IN")
    first_chunk = await anext(stream_gen)
    assert first_chunk == b"part1"
    await stream_gen.aclose()


@pytest.mark.asyncio
async def test_dns_getaddrinfo_maps_to_retryable_network_error_and_drops_ipv4_pin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket
    from backend.app.voice.providers.sarvam import SarvamNetworkError
    from backend.app.voice.providers.sarvam.exceptions import map_sarvam_exception

    # 1. Raw socket.gaierror (e.g. Windows [Errno 11001] getaddrinfo failed) maps to retryable SarvamNetworkError
    mapped = map_sarvam_exception(socket.gaierror(11001, "getaddrinfo failed"))
    assert isinstance(mapped, SarvamNetworkError)
    assert mapped.is_retryable is True
    assert mapped.error_code == "sarvam_network_error"

    # 2. HTTP ConnectError / gaierror retries reset pooled client and drop strict IPv4 pinning for NAT64/dual-stack
    provider = SarvamSpeechProvider(
        settings=_make_settings(sarvam_prefer_ipv4=True, sarvam_max_retries=1)
    )
    assert provider.client_manager._prefer_ipv4_runtime is True

    calls = 0

    async def flaky_call() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("[Errno 11001] getaddrinfo failed")
        return "recovered-ok"

    res = await provider.client_manager.execute_with_retry("stt.transcribe", flaky_call)
    assert res == "recovered-ok"
    assert calls == 2
    assert provider.client_manager._prefer_ipv4_runtime is False

    # 3. Streaming WS falls back from AF_INET to AF_UNSPEC immediately when AF_INET hits getaddrinfo failed
    ws_families_tried: list[int] = []

    class FakeWSProtocol:
        async def close(self) -> None:
            return None

    class FakeWSSocketClient:
        def __init__(self, *, websocket: Any) -> None:
            self.websocket = websocket

    @asynccontextmanager
    async def fake_ws_connect(_url: str, *, family: int = 0, **_kwargs: Any):
        ws_families_tried.append(family)
        if family == socket.AF_INET:
            raise socket.gaierror(11001, "getaddrinfo failed")
        yield FakeWSProtocol()

    monkeypatch.setattr(
        "backend.app.voice.providers.sarvam.client.websockets_client_connect",
        fake_ws_connect,
    )
    provider2 = SarvamSpeechProvider(settings=_make_settings(sarvam_prefer_ipv4=True))
    real_sdk = await provider2.client_manager.get_sdk_client()
    async with provider2.client_manager.open_sdk_websocket(
        sdk=real_sdk,
        path="/speech-to-text-realtime/ws",
        params={"model": "saaras:v4"},
        socket_cls=FakeWSSocketClient,
        fallback_connect=real_sdk.speech_to_text_realtime_streaming.connect,
    ) as ws_client:
        assert isinstance(ws_client, FakeWSSocketClient)

    assert ws_families_tried == [socket.AF_INET, socket.AF_UNSPEC]
    assert provider2.client_manager._prefer_ipv4_runtime is False
    await provider2.aclose()
