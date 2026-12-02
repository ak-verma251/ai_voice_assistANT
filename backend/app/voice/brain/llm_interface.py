"""Provider-agnostic LLM interfaces and message/tool contracts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from asyncio import Event
from typing import Any, AsyncIterator, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class LLMError(Exception):
    """Base error raised by LLM providers."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        is_retryable: bool = False,
        cause: Optional[BaseException] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.is_retryable = is_retryable
        if cause is not None:
            self.__cause__ = cause


class LLMConfigurationError(LLMError):
    """Raised when GEMINI_API_KEY or model config is missing/invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, is_retryable=False)


class LLMAuthenticationError(LLMError):
    """Raised on 401/403 API credential rejections."""

    def __init__(self, message: str, *, cause: Optional[BaseException] = None) -> None:
        super().__init__(message, status_code=401, is_retryable=False, cause=cause)


class LLMRateLimitError(LLMError):
    """Raised on 429 quota/rate-limit errors."""

    def __init__(self, message: str, *, cause: Optional[BaseException] = None) -> None:
        super().__init__(message, status_code=429, is_retryable=True, cause=cause)


class LLMTimeoutError(LLMError):
    """Raised when LLM inference exceeds configured deadline."""

    def __init__(self, message: str, *, cause: Optional[BaseException] = None) -> None:
        super().__init__(message, status_code=408, is_retryable=True, cause=cause)


class LLMUnavailableError(LLMError):
    """Raised when all candidate models are unavailable or cooling down."""

    def __init__(self, message: str, *, cause: Optional[BaseException] = None) -> None:
        super().__init__(message, status_code=503, is_retryable=True, cause=cause)


class ToolDefinition(BaseModel):
    """Structured tool schema passed to the reasoning model."""

    name: str
    description: str
    parameters_schema: Dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )


class ToolCall(BaseModel):
    """Structured tool invocation requested by the LLM."""

    call_id: str = ""
    name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    thought_signature: Optional[bytes] = None


class ToolResultMessage(BaseModel):
    """Serialized tool execution output returned to the LLM."""

    call_id: str = ""
    name: str
    result: Dict[str, Any] = Field(default_factory=dict)
    is_error: bool = False


class ConversationMessage(BaseModel):
    """Provider-independent conversation message."""

    role: Literal["user", "assistant", "tool"]
    content: str = ""
    tool_calls: List[ToolCall] = Field(default_factory=list)
    tool_results: List[ToolResultMessage] = Field(default_factory=list)
    language_code: Optional[str] = None


class LLMGenerationConfig(BaseModel):
    """Provider-agnostic generation hyperparameters."""

    temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=320, ge=32, le=4096)
    timeout_sec: float = Field(default=15.0, ge=1.0, le=120.0)
    thinking_budget: Optional[int] = 0


class LLMStreamChunk(BaseModel):
    """Normalized streamed item emitted during LLM reasoning."""

    event_type: Literal["text", "tool_call", "done"]
    text_delta: str = ""
    tool_calls: List[ToolCall] = Field(default_factory=list)
    model_used: Optional[str] = None
    finish_reason: Optional[str] = None


class LLMResponse(BaseModel):
    """Complete aggregated response for non-streaming calls."""

    text: str = ""
    tool_calls: List[ToolCall] = Field(default_factory=list)
    model_used: Optional[str] = None
    finish_reason: Optional[str] = None


class LLMProviderInterface(ABC):
    """Abstract contract keeping the voice brain decoupled from Gemini."""

    @abstractmethod
    def get_provider_name(self) -> str:
        """Return provider identifier (e.g. 'gemini')."""

    @abstractmethod
    async def warmup(self) -> Dict[str, Any]:
        """Pre-initialize underlying HTTP/TLS client and return readiness info."""

    @abstractmethod
    def generate_stream(
        self,
        *,
        messages: List[ConversationMessage],
        system_instruction: str,
        tools: Optional[List[ToolDefinition]] = None,
        config: Optional[LLMGenerationConfig] = None,
        cancel_event: Optional[Event] = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        """Stream text deltas and structured tool calls asynchronously."""

    async def generate(
        self,
        *,
        messages: List[ConversationMessage],
        system_instruction: str,
        tools: Optional[List[ToolDefinition]] = None,
        config: Optional[LLMGenerationConfig] = None,
        cancel_event: Optional[Event] = None,
    ) -> LLMResponse:
        """Collect complete streamed response into a single LLMResponse."""
        text_parts: List[str] = []
        tool_calls: List[ToolCall] = []
        model_used: Optional[str] = None
        finish_reason: Optional[str] = None

        async for chunk in self.generate_stream(
            messages=messages,
            system_instruction=system_instruction,
            tools=tools,
            config=config,
            cancel_event=cancel_event,
        ):
            if chunk.event_type == "text" and chunk.text_delta:
                text_parts.append(chunk.text_delta)
            elif chunk.event_type == "tool_call" and chunk.tool_calls:
                tool_calls.extend(chunk.tool_calls)
            elif chunk.event_type == "done":
                model_used = chunk.model_used or model_used
                finish_reason = chunk.finish_reason or finish_reason

        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            model_used=model_used,
            finish_reason=finish_reason,
        )

    @abstractmethod
    async def aclose(self) -> None:
        """Release underlying client resources gracefully."""
