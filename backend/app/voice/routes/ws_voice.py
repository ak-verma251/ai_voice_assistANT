"""FastAPI WebSocket Voice Gateway endpoint (`WS /api/v1/voice/ws`)."""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from ..runtime import VoiceGatewayRuntime
from ..schemas.events import (
    AssistantErrorEvent,
    AudioChunkEvent,
    AudioEndEvent,
    ConversationCancelEvent,
    LanguageChangeEvent,
    SessionClearEvent,
    SessionEndEvent,
    SessionStartEvent,
    parse_client_event,
)
from ..tools.permission_manager import VoiceAuthError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/voice", tags=["Voice WebSocket"])


@router.websocket("/ws")
async def voice_websocket_endpoint(websocket: WebSocket) -> None:
    """Full-duplex WebSocket endpoint separating JSON control events and binary PCM audio."""
    runtime: VoiceGatewayRuntime | None = getattr(websocket.app.state, "voice_runtime", None)
    if runtime is None:
        await websocket.close(code=1013, reason="Voice gateway initializing")
        return

    await websocket.accept()

    async def _send_event(event) -> None:
        await websocket.send_text(event.model_dump_json())

    pre_auth_token = (
        websocket.headers.get("authorization")
        or websocket.query_params.get("token")
        or None
    )
    if pre_auth_token:
        try:
            runtime.permission_manager.authenticate_token(pre_auth_token)
        except VoiceAuthError as exc:
            await _send_event(
                AssistantErrorEvent(
                    code=exc.code,
                    message=exc.message,
                    recoverable=False,
                )
            )
            await websocket.close(code=1008, reason="Authentication failed")
            return

    handler = runtime.stream_manager.create_session(
        send_event=_send_event,
        initial_auth_token=pre_auth_token,
    )
    initial_session_id = handler.session_id
    idle_timeout = runtime.settings.ws_idle_timeout_sec

    try:
        while True:
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=idle_timeout)
            except asyncio.TimeoutError:
                await _send_event(
                    AssistantErrorEvent(
                        session_id=handler.session_id,
                        code="session_idle_timeout",
                        message="Voice session closed due to inactivity.",
                        recoverable=True,
                    )
                )
                await websocket.close(code=1000, reason="Idle timeout")
                break

            msg_type = message.get("type")
            if msg_type == "websocket.disconnect":
                break

            if message.get("bytes") is not None:
                await handler.handle_binary_frame(message["bytes"])
                continue

            raw_text = message.get("text")
            if raw_text is None:
                continue

            try:
                payload = json.loads(raw_text)
                if not isinstance(payload, dict):
                    raise ValueError("WebSocket JSON frame must be an object.")
                event = parse_client_event(payload)
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                await _send_event(
                    AssistantErrorEvent(
                        session_id=handler.session_id,
                        code="invalid_event_schema",
                        message=f"Invalid WebSocket JSON event: {exc}",
                        recoverable=True,
                    )
                )
                continue

            if isinstance(event, SessionStartEvent):
                prev_id = handler.session_id
                started = await handler.handle_session_start(event)
                if not started:
                    await websocket.close(code=1008, reason="Authentication failed")
                    break
                if handler.session_id != prev_id:
                    runtime.stream_manager.register_session_id(prev_id, handler)
            elif isinstance(event, AudioChunkEvent):
                await handler.handle_audio_chunk_event(event)
            elif isinstance(event, AudioEndEvent):
                await handler.handle_audio_end(event)
            elif isinstance(event, ConversationCancelEvent):
                await handler.handle_conversation_cancel(event)
            elif isinstance(event, LanguageChangeEvent):
                await handler.handle_language_change(event)
            elif isinstance(event, SessionClearEvent):
                prev_id = handler.session_id
                await handler.handle_session_clear(event)
                if handler.session_id != prev_id:
                    runtime.stream_manager.register_session_id(prev_id, handler)
            elif isinstance(event, SessionEndEvent):
                await handler.handle_session_end(event)
                await websocket.close(code=1000, reason="Session ended")
                break

    except WebSocketDisconnect:
        logger.debug("Voice WebSocket disconnected: session=%s", handler.session_id)
    except Exception as exc:
        logger.exception("Unhandled Voice WebSocket error in session=%s: %s", handler.session_id, exc)
        try:
            await _send_event(
                AssistantErrorEvent(
                    session_id=handler.session_id,
                    code="internal_gateway_error",
                    message="Voice gateway encountered an unexpected error.",
                    recoverable=False,
                )
            )
        except Exception:
            pass
    finally:
        await runtime.stream_manager.remove_session(handler.session_id)
        if handler.session_id != initial_session_id:
            await runtime.stream_manager.remove_session(initial_session_id)
