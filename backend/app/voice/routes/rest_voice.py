"""FastAPI REST endpoints for Voice Gateway health, language capabilities, STT, and proxied TTS streaming."""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from ..providers.base import STTMode, TTSAudioFormat
from ..providers.sarvam.exceptions import (
    SarvamAuthenticationError,
    SarvamBadRequestError,
    SarvamConfigurationError,
    SarvamError,
    SarvamRateLimitError,
    SarvamUnsupportedLanguageError,
)
from ..runtime import VoiceGatewayRuntime
from ..schemas.voice import (
    PrivacyPolicyStatusResponse,
    SessionDeleteResponse,
    TranscribeResponse,
    TTSStreamRequest,
    VoiceHealthResponse,
)
from ..services.language_manager import TTSStrategy
from ..tools.permission_manager import SessionIdentity, ToolPermissionError, VoiceAuthError

router = APIRouter(prefix="/api/v1/voice", tags=["Voice Assistant"])

_MEDIA_TYPE_BY_CODEC = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "linear16": "audio/pcm",
    "opus": "audio/opus",
    "aac": "audio/aac",
    "flac": "audio/flac",
    "mulaw": "audio/mulaw",
    "alaw": "audio/alaw",
}


def _get_runtime(request: Request) -> VoiceGatewayRuntime:
    runtime = getattr(request.app.state, "voice_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Voice gateway runtime is not initialized.")
    return runtime


def _authorize_rest_caller(request: Request, runtime: VoiceGatewayRuntime) -> SessionIdentity:
    auth_header = request.headers.get("authorization")
    if auth_header:
        try:
            return runtime.permission_manager.authenticate_token(auth_header)
        except VoiceAuthError as exc:
            raise HTTPException(status_code=401, detail=exc.message) from exc
    if runtime.settings.voice_require_rest_auth:
        raise HTTPException(status_code=401, detail="Authentication token required.")
    return runtime.permission_manager.authenticate_token(None)


def _map_http_error(exc: SarvamError) -> HTTPException:
    if isinstance(exc, SarvamUnsupportedLanguageError):
        return HTTPException(status_code=422, detail=exc.message)
    if isinstance(exc, SarvamBadRequestError):
        return HTTPException(status_code=400, detail=exc.message)
    if isinstance(exc, (SarvamAuthenticationError, SarvamConfigurationError)):
        return HTTPException(status_code=503, detail="Speech service authentication/configuration unavailable.")
    if isinstance(exc, SarvamRateLimitError):
        return HTTPException(status_code=429, detail=exc.message)
    return HTTPException(status_code=502, detail=exc.message)


@router.get("/health", response_model=VoiceHealthResponse)
async def voice_health(request: Request) -> VoiceHealthResponse:
    runtime = _get_runtime(request)
    settings = runtime.settings
    llm_info = await runtime.warmup()
    return VoiceHealthResponse(
        status="ok",
        sarvam_configured=bool(settings.get_sarvam_api_key()),
        gemini_configured=bool(settings.get_gemini_api_key()),
        stt_model=settings.sarvam_stt_model,
        tts_model=settings.sarvam_tts_model,
        llm_model=settings.gemini_model,
        active_sessions=runtime.stream_manager.active_session_count,
        llm_warmup=llm_info,
    )


@router.get("/languages")
async def list_supported_languages(request: Request, priority_only: bool = False) -> dict:
    runtime = _get_runtime(request)
    entries = runtime.language_manager.list_capabilities(priority_only=priority_only)
    return {
        "stt_model": runtime.settings.sarvam_stt_model,
        "tts_model": runtime.settings.sarvam_tts_model,
        "languages": [entry.model_dump() for entry in entries],
    }


@router.get("/tools")
async def list_registered_tools(request: Request) -> dict:
    runtime = _get_runtime(request)
    identity = _authorize_rest_caller(request, runtime)
    tools = runtime.tool_registry.describe_tools() if runtime.tool_registry else []
    return {
        "caller_role": identity.role,
        "authenticated": identity.authenticated,
        "tools": tools,
    }


@router.post("/transcribe", response_model=TranscribeResponse)
async def transcribe_audio(
    request: Request,
    file: UploadFile = File(...),
    language_code: str = Form(default="auto"),
    mode: STTMode = Form(default=STTMode.TRANSCRIBE),
) -> TranscribeResponse:
    runtime = _get_runtime(request)
    _authorize_rest_caller(request, runtime)
    audio_bytes = await file.read()
    if len(audio_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio file exceeds 10 MB limit.")

    try:
        res = await runtime.speech_provider.transcribe(
            audio_bytes,
            language_code=language_code,
            mode=mode,
            filename=file.filename or "audio.wav",
        )
    except SarvamError as exc:
        raise _map_http_error(exc) from exc

    return TranscribeResponse(
        text=res.text,
        detected_language=res.detected_language,
        language_confidence=res.language_confidence,
        mode=res.mode.value,
        request_id=res.request_id,
    )


@router.post("/tts/stream")
async def proxy_tts_stream(request: Request, payload: TTSStreamRequest) -> StreamingResponse:
    """Server-side streaming proxy to Sarvam `POST /text-to-speech/stream` (keeps API key hidden)."""
    runtime = _get_runtime(request)
    _authorize_rest_caller(request, runtime)
    audio_format = TTSAudioFormat(payload.output_audio_codec)

    # Validate language/speaker up front before opening StreamingResponse so errors map cleanly to HTTP status
    tts_plan = runtime.language_manager.resolve_tts_plan(
        payload.language_code,
        preferred_speaker=payload.speaker,
    )
    resolved_lang = tts_plan.language_code
    resolved_codec = payload.output_audio_codec

    if tts_plan.sarvam_tts_supported:
        stream_iter = runtime.speech_provider.synthesize_stream(
            payload.text,
            language_code=tts_plan.language_code,
            speaker=tts_plan.sarvam_speaker,
            audio_format=audio_format,
            sample_rate=payload.speech_sample_rate,
            bitrate=payload.output_audio_bitrate,
            pace=payload.pace,
            pitch=payload.pitch,
            loudness=payload.loudness,
            temperature=payload.temperature,
            enable_preprocessing=payload.enable_preprocessing,
        )
    elif (
        tts_plan.strategy == TTSStrategy.GATEWAY_FALLBACK
        and runtime.regional_tts is not None
        and runtime.regional_tts.is_available(tts_plan.language_code)
    ):
        reg_fmt, _reg_sr, _reg_voice, stream_iter = await runtime.regional_tts.synthesize_stream(
            payload.text,
            language_code=tts_plan.language_code,
            speaker=payload.speaker,
            prefer_wav_for_pcm=(audio_format == TTSAudioFormat.WAV),
        )
        resolved_codec = reg_fmt.value
    else:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Sarvam Bulbul TTS does not support '{tts_plan.language_code}'. "
                "Use browser Web Speech API fallback (`speechSynthesis`)."
            ),
        )

    # Prime the first chunk so pre-stream Sarvam validation/auth errors return proper HTTP status codes.
    try:
        first_chunk = await anext(stream_iter)
    except StopAsyncIteration:
        first_chunk = b""
    except SarvamError as exc:
        raise _map_http_error(exc) from exc

    async def _byte_generator():
        if first_chunk:
            yield first_chunk
        async for chunk in stream_iter:
            if chunk:
                yield chunk

    media_type = _MEDIA_TYPE_BY_CODEC.get(resolved_codec, "audio/mpeg")
    return StreamingResponse(
        _byte_generator(),
        media_type=media_type,
        headers={
            "Cache-Control": "no-store",
            "X-Voice-Language": resolved_lang,
        },
    )


@router.get("/privacy", response_model=PrivacyPolicyStatusResponse)
async def get_privacy_policy_status(request: Request) -> PrivacyPolicyStatusResponse:
    """Return verifiable conversation retention & zero-raw-audio policy telemetry."""
    runtime = _get_runtime(request)
    return PrivacyPolicyStatusResponse(**runtime.retention_manager.get_privacy_status())


@router.delete("/sessions/{session_id}", response_model=SessionDeleteResponse)
async def delete_voice_session(request: Request, session_id: str) -> SessionDeleteResponse:
    """Explicitly terminate and purge all conversation memory for `session_id` (owner or ADMIN only)."""
    runtime = _get_runtime(request)
    auth_header = request.headers.get("authorization")
    resume_token = request.headers.get("x-voice-resume-token")
    if auth_header:
        try:
            caller = runtime.permission_manager.authenticate_token(auth_header)
        except VoiceAuthError as exc:
            raise HTTPException(status_code=401, detail=exc.message) from exc
    else:
        caller = SessionIdentity(authenticated=False, role="GUEST", roles=("GUEST",))

    try:
        purge_result = await runtime.retention_manager.purge_session(
            session_id,
            caller_identity=caller,
            resume_token=resume_token,
            require_owner=True,
            reason="rest_delete",
        )
    except VoiceAuthError as exc:
        raise HTTPException(status_code=401, detail=exc.message) from exc
    except ToolPermissionError as exc:
        raise HTTPException(status_code=403, detail=exc.message) from exc

    if not purge_result.purged:
        raise HTTPException(status_code=404, detail="Voice session not found or already expired.")

    return SessionDeleteResponse(
        deleted=True,
        session_id=purge_result.session_id,
        reason=purge_result.reason,
        purged_turns=purge_result.purged_turns,
        raw_audio_stored=purge_result.raw_audio_stored,
    )
