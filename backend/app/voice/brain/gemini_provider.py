"""Google Gemini implementation of LLMProviderInterface using `google-genai`."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Set

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from ..config import VoiceSettings, get_voice_settings
from ..providers.sarvam.exceptions import scrub_secret
from .llm_interface import (
    ConversationMessage,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMError,
    LLMGenerationConfig,
    LLMProviderInterface,
    LLMRateLimitError,
    LLMStreamChunk,
    LLMTimeoutError,
    LLMUnavailableError,
    ToolCall,
    ToolDefinition,
)

logger = logging.getLogger(__name__)

# Models known to support ThinkingConfig(thinking_budget=0) for ultra-low voice latency
_THINKING_ZERO_SUPPORTED_PREFIXES = (
    "gemini-2.5-flash",
    "gemini-3.1-flash",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
)


class GeminiProvider(LLMProviderInterface):
    """Modular Google Gemini reasoning provider with streaming, tool calling, and failover."""

    def __init__(self, settings: Optional[VoiceSettings] = None) -> None:
        self._settings = settings or get_voice_settings()
        self._client: Optional[genai.Client] = None
        self._client_key_hash: Optional[int] = None
        self._model_cooldown_until: Dict[str, float] = {}
        self._no_thinking_cfg_models: Set[str] = set()
        self._lock = asyncio.Lock()

    def get_provider_name(self) -> str:
        return "gemini"

    def _require_api_key(self) -> str:
        key = self._settings.get_gemini_api_key()
        if not key or key.upper() in {"GEMINI_API_KEY", "YOUR_GEMINI_API_KEY"}:
            raise LLMConfigurationError(
                "GEMINI_API_KEY is missing or unset. Configure it in backend `.env`."
            )
        return key

    async def _get_client(self) -> genai.Client:
        api_key = self._require_api_key()
        key_hash = hash(api_key)
        async with self._lock:
            if self._client is None or self._client_key_hash != key_hash:
                # Gemini HttpOptions timeout is expressed in milliseconds (>= 10,000ms recommended).
                timeout_ms = max(10_000, int(self._settings.gemini_timeout_sec * 1000))
                self._client = genai.Client(
                    api_key=api_key,
                    http_options=types.HttpOptions(
                        timeout=timeout_ms,
                        retry_options=types.HttpRetryOptions(attempts=1),
                    ),
                )
                self._client_key_hash = key_hash
            return self._client

    def _get_candidate_models(self) -> List[str]:
        now = time.monotonic()
        candidates = self._settings.get_gemini_fallback_list()
        healthy = [m for m in candidates if self._model_cooldown_until.get(m, 0.0) <= now]
        if healthy:
            return healthy
        return sorted(candidates, key=lambda m: self._model_cooldown_until.get(m, 0.0))

    def _supports_thinking_zero(self, model_name: str) -> bool:
        if model_name in self._no_thinking_cfg_models:
            return False
        return any(model_name.startswith(prefix) for prefix in _THINKING_ZERO_SUPPORTED_PREFIXES)

    def _build_config(
        self,
        *,
        model_name: str,
        system_instruction: str,
        tools: Optional[List[ToolDefinition]],
        gen_cfg: LLMGenerationConfig,
        use_thinking_cfg: bool = True,
    ) -> types.GenerateContentConfig:
        kwargs: Dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": gen_cfg.temperature,
            "max_output_tokens": gen_cfg.max_output_tokens,
        }
        if tools:
            declarations = [
                types.FunctionDeclaration(
                    name=tool.name,
                    description=tool.description,
                    parameters_json_schema=tool.parameters_schema,
                )
                for tool in tools
            ]
            kwargs["tools"] = [types.Tool(function_declarations=declarations)]

        if (
            use_thinking_cfg
            and gen_cfg.thinking_budget is not None
            and self._supports_thinking_zero(model_name)
        ):
            kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_budget=gen_cfg.thinking_budget
            )

        return types.GenerateContentConfig(**kwargs)

    @staticmethod
    def _build_contents(messages: List[ConversationMessage]) -> List[types.Content]:
        contents: List[types.Content] = []
        for msg in messages:
            if msg.role == "user":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=msg.content)],
                    )
                )
            elif msg.role == "assistant":
                parts: List[types.Part] = []
                if msg.content:
                    parts.append(types.Part.from_text(text=msg.content))
                for call in msg.tool_calls:
                    fc = types.FunctionCall(
                        id=call.call_id or None,
                        name=call.name,
                        args=call.arguments,
                    )
                    parts.append(
                        types.Part(
                            function_call=fc,
                            thought_signature=call.thought_signature,
                        )
                    )
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
            elif msg.role == "tool":
                tool_parts: List[types.Part] = []
                for res in msg.tool_results:
                    payload = dict(res.result)
                    if res.is_error and "error" not in payload:
                        payload = {"error": payload}
                    tool_parts.append(
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=res.call_id or None,
                                name=res.name,
                                response=payload,
                            )
                        )
                    )
                if tool_parts:
                    contents.append(types.Content(role="user", parts=tool_parts))
        return contents

    def _map_exception(self, model_name: str, exc: Exception) -> tuple[LLMError, bool]:
        """Classify Gemini error, update circuit breaker, and indicate thinking-config retry."""
        secret = self._settings.get_gemini_api_key()
        cleaned = scrub_secret(str(exc), secret)
        status = getattr(exc, "code", None)

        if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
            return LLMTimeoutError(f"Gemini model '{model_name}' timed out: {cleaned}", cause=exc), False

        if status in (401, 403) or "API_KEY_INVALID" in cleaned:
            return (
                LLMAuthenticationError("Gemini API authentication failed. Verify GEMINI_API_KEY.", cause=exc),
                False,
            )

        if status == 400 and "INVALID_ARGUMENT" in cleaned and "deadline" not in cleaned.lower():
            if model_name not in self._no_thinking_cfg_models:
                self._no_thinking_cfg_models.add(model_name)
                return LLMError(cleaned, status_code=400, is_retryable=True, cause=exc), True

        if status in (429, 500, 502, 503, 504, 404) or any(
            token in cleaned for token in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "404", "NOT_FOUND")
        ):
            is_quota_or_missing = (
                status in (429, 404)
                or "429" in cleaned
                or "RESOURCE_EXHAUSTED" in cleaned
                or "404" in cleaned
                or "NOT_FOUND" in cleaned
            )
            cooldown = (
                self._settings.gemini_model_cooldown_sec
                if is_quota_or_missing
                else min(self._settings.gemini_model_cooldown_sec, 45.0)
            )
            self._model_cooldown_until[model_name] = time.monotonic() + cooldown
            if status == 429 or "RESOURCE_EXHAUSTED" in cleaned:
                return LLMRateLimitError(f"Gemini rate limit on '{model_name}': {cleaned}", cause=exc), False
            return LLMUnavailableError(f"Gemini model '{model_name}' unavailable: {cleaned}", cause=exc), False

        if isinstance(exc, genai_errors.APIError):
            return LLMError(f"Gemini API error ({status}): {cleaned}", status_code=status, is_retryable=False, cause=exc), False

        return LLMUnavailableError(f"Unexpected Gemini error on '{model_name}': {cleaned}", cause=exc), False

    async def warmup(self) -> Dict[str, Any]:
        key_configured = bool(self._settings.get_gemini_api_key())
        if key_configured:
            try:
                await self._get_client()
            except Exception:
                key_configured = False
        return {
            "provider": "gemini",
            "ready": key_configured,
            "configured_model": self._settings.gemini_model,
            "active_models": self._get_candidate_models(),
        }

    async def generate_stream(
        self,
        *,
        messages: List[ConversationMessage],
        system_instruction: str,
        tools: Optional[List[ToolDefinition]] = None,
        config: Optional[LLMGenerationConfig] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        """Stream text tokens and structured function calls from Gemini with automatic failover."""
        gen_cfg = config or LLMGenerationConfig(
            temperature=self._settings.gemini_temperature,
            max_output_tokens=self._settings.gemini_max_output_tokens,
            timeout_sec=self._settings.gemini_timeout_sec,
        )
        client = await self._get_client()
        contents = self._build_contents(messages)
        candidates = self._get_candidate_models()
        last_error: Optional[LLMError] = None

        for model_name in candidates:
            for attempt_idx in range(2):
                if cancel_event is not None and cancel_event.is_set():
                    return

                emitted_any = False
                collected_calls: List[ToolCall] = []
                finish_reason: Optional[str] = None

                try:
                    sdk_cfg = self._build_config(
                        model_name=model_name,
                        system_instruction=system_instruction,
                        tools=tools,
                        gen_cfg=gen_cfg,
                        use_thinking_cfg=(attempt_idx == 0),
                    )
                    stream = await asyncio.wait_for(
                        client.aio.models.generate_content_stream(
                            model=model_name,
                            contents=contents,
                            config=sdk_cfg,
                        ),
                        timeout=gen_cfg.timeout_sec,
                    )

                    async for chunk in stream:
                        if cancel_event is not None and cancel_event.is_set():
                            return

                        cand_list = getattr(chunk, "candidates", None) or []
                        if not cand_list:
                            continue
                        cand = cand_list[0]
                        if getattr(cand, "finish_reason", None):
                            finish_reason = str(cand.finish_reason)

                        content = getattr(cand, "content", None)
                        parts = getattr(content, "parts", None) or []
                        for part in parts:
                            if getattr(part, "thought", False):
                                continue
                            text_piece = getattr(part, "text", None)
                            if text_piece:
                                emitted_any = True
                                yield LLMStreamChunk(
                                    event_type="text",
                                    text_delta=text_piece,
                                    model_used=model_name,
                                )
                            fc = getattr(part, "function_call", None)
                            if fc is not None and getattr(fc, "name", None):
                                call = ToolCall(
                                    call_id=getattr(fc, "id", None) or "",
                                    name=fc.name,
                                    arguments=dict(getattr(fc, "args", None) or {}),
                                    thought_signature=getattr(part, "thought_signature", None),
                                )
                                collected_calls.append(call)

                    if collected_calls:
                        emitted_any = True
                        yield LLMStreamChunk(
                            event_type="tool_call",
                            tool_calls=collected_calls,
                            model_used=model_name,
                        )

                    yield LLMStreamChunk(
                        event_type="done",
                        model_used=model_name,
                        finish_reason=finish_reason,
                    )
                    return

                except (GeneratorExit, asyncio.CancelledError):
                    raise
                except Exception as exc:
                    mapped_err, retry_without_thinking = self._map_exception(model_name, exc)
                    last_error = mapped_err

                    # Never retry or switch models if user already received partial streamed output
                    # or if credentials themselves are invalid.
                    if isinstance(mapped_err, LLMAuthenticationError) or emitted_any:
                        raise mapped_err from exc

                    if retry_without_thinking and attempt_idx == 0:
                        continue
                    logger.warning(
                        "Gemini model '%s' failed (%s); failing over to next candidate.",
                        model_name,
                        getattr(mapped_err, "status_code", None) or type(mapped_err).__name__,
                    )
                    break

        if last_error is not None:
            raise last_error
        raise LLMUnavailableError("No healthy Gemini models available.")

    async def aclose(self) -> None:
        async with self._lock:
            if self._client is not None:
                try:
                    await self._client.aio.aclose()
                except Exception:
                    pass
            self._client = None
            self._client_key_hash = None
