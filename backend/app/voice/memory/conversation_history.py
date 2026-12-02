"""Bounded conversation turn schema, sanitization, and zero-raw-audio storage guards."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

from pydantic import BaseModel, Field

from ..brain.llm_interface import ConversationMessage, ToolCall, ToolResultMessage

RAW_AUDIO_FORBIDDEN_KEYS = frozenset(
    {
        "audio",
        "audio_bytes",
        "audio_b64",
        "audio_data",
        "pcm",
        "pcm_bytes",
        "wav",
        "wav_bytes",
        "raw_audio",
        "samples",
    }
)

SENSITIVE_SECRET_KEYS = frozenset(
    {
        "auth_token",
        "access_token",
        "refresh_token",
        "password",
        "secret",
        "api_key",
        "authorization",
        "jwt",
        "resume_token",
        "resume_secret_hash",
    }
)

_DATA_AUDIO_URI_RE = re.compile(r"data:audio/[^;,\s]+;base64,[A-Za-z0-9+/=]+", re.IGNORECASE)


class RawAudioStorageError(ValueError):
    """Raised if raw audio bytes or forbidden audio blobs are submitted for persistent storage."""


class ActiveEntities(BaseModel):
    """Recent HunarLink entities discussed in the current session for follow-up queries."""

    last_product_id: Optional[str] = None
    last_product_title: Optional[str] = None
    last_category: Optional[str] = None
    last_order_id: Optional[str] = None
    last_seller_id: Optional[str] = None
    last_wholesale_listing_id: Optional[str] = None
    recent_product_ids: List[str] = Field(default_factory=list)

    def to_compact_dict(self) -> Dict[str, Any]:
        """Return non-empty active entity fields only."""
        dumped = self.model_dump(exclude_none=True)
        if not dumped.get("recent_product_ids"):
            dumped.pop("recent_product_ids", None)
        return dumped


def strip_raw_audio_and_secrets(value: Any, *, _depth: int = 0) -> Any:
    """Recursively remove raw audio buffers and redact credential fields from stored payloads."""
    if _depth > 8:
        return "[truncated]"

    if isinstance(value, (bytes, bytearray, memoryview)):
        return "[omitted_binary]"

    if isinstance(value, str):
        if _DATA_AUDIO_URI_RE.search(value):
            return _DATA_AUDIO_URI_RE.sub("[omitted_audio_uri]", value)
        return value

    if isinstance(value, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            lowered = key_str.lower()
            if lowered in RAW_AUDIO_FORBIDDEN_KEYS:
                continue
            if lowered in SENSITIVE_SECRET_KEYS:
                cleaned[key_str] = "[REDACTED]"
                continue
            cleaned[key_str] = strip_raw_audio_and_secrets(v, _depth=_depth + 1)
        return cleaned

    if isinstance(value, (list, tuple)):
        return [strip_raw_audio_and_secrets(item, _depth=_depth + 1) for item in value]

    return value


def contains_raw_audio(obj: Any, *, _depth: int = 0) -> bool:
    """Return True if any structure holds raw audio bytes, data URIs, or audio payload keys."""
    if _depth > 10 or obj is None:
        return False

    if isinstance(obj, (bytes, bytearray, memoryview)):
        return True

    if isinstance(obj, str):
        return bool(_DATA_AUDIO_URI_RE.search(obj))

    if isinstance(obj, ToolCall):
        # Preserve Gemini cryptographic thought_signature while still inspecting tool arguments.
        return contains_raw_audio(obj.arguments, _depth=_depth + 1)

    if isinstance(obj, ToolResultMessage):
        return contains_raw_audio(obj.result, _depth=_depth + 1)

    if isinstance(obj, ConversationMessage):
        if contains_raw_audio(obj.content, _depth=_depth + 1):
            return True
        if any(contains_raw_audio(tc, _depth=_depth + 1) for tc in obj.tool_calls):
            return True
        if any(contains_raw_audio(tr, _depth=_depth + 1) for tr in obj.tool_results):
            return True
        return False

    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in RAW_AUDIO_FORBIDDEN_KEYS:
                return True
            if contains_raw_audio(v, _depth=_depth + 1):
                return True
        return False

    if isinstance(obj, (list, tuple)):
        return any(contains_raw_audio(item, _depth=_depth + 1) for item in obj)

    return False


def enforce_no_raw_audio(obj: Any) -> None:
    """Raise RawAudioStorageError if raw audio payloads appear in conversation memory."""
    if contains_raw_audio(obj):
        raise RawAudioStorageError(
            "Conversation memory privacy policy forbids storing raw audio frames or binary audio payloads."
        )


def _clip_text(text: str, max_chars: int) -> str:
    stripped = _DATA_AUDIO_URI_RE.sub("[omitted_audio_uri]", text or "")
    if len(stripped) <= max_chars:
        return stripped
    return stripped[: max_chars - 3].rstrip() + "..."


def sanitize_conversation_message(
    msg: ConversationMessage,
    *,
    max_chars: int = 4000,
    allow_raw_audio: bool = False,
) -> ConversationMessage:
    """Validate, bound, and sanitize a ConversationMessage before storing in session history."""
    if not allow_raw_audio and (
        isinstance(msg.content, (bytes, bytearray, memoryview))
        or _DATA_AUDIO_URI_RE.search(msg.content or "")
    ):
        raise RawAudioStorageError("Raw audio data URLs or bytes cannot be stored in text history.")

    sanitized_calls = [
        ToolCall(
            call_id=tc.call_id,
            name=tc.name,
            arguments=strip_raw_audio_and_secrets(tc.arguments),
            thought_signature=tc.thought_signature,
        )
        for tc in msg.tool_calls
    ]

    sanitized_results = [
        ToolResultMessage(
            call_id=tr.call_id,
            name=tr.name,
            result=strip_raw_audio_and_secrets(tr.result),
            is_error=tr.is_error,
        )
        for tr in msg.tool_results
    ]

    return ConversationMessage(
        role=msg.role,
        content=_clip_text(msg.content, max_chars=max_chars),
        tool_calls=sanitized_calls,
        tool_results=sanitized_results,
        language_code=msg.language_code,
    )


def trim_messages_to_turn_window(
    messages: List[ConversationMessage],
    max_turns: int,
) -> List[ConversationMessage]:
    """Keep at most `max_turns` user turns aligned cleanly at `role == 'user'` boundaries."""
    limit = max(1, int(max_turns))
    user_indices = [idx for idx, m in enumerate(messages) if m.role == "user"]
    if len(user_indices) > limit:
        cutoff_idx = user_indices[-limit]
        return list(messages[cutoff_idx:])
    return list(messages)


class BoundedConversationHistory:
    """Stateless-policy helper validating and trimming a bounded list of turns."""

    def __init__(
        self,
        *,
        max_turns: int = 8,
        max_message_chars: int = 4000,
        persist_raw_audio: bool = False,
    ) -> None:
        self.max_turns = max(1, int(max_turns))
        self.max_message_chars = max(256, int(max_message_chars))
        self.persist_raw_audio = bool(persist_raw_audio)

    def sanitize_and_append(
        self,
        existing: List[ConversationMessage],
        incoming: Iterable[ConversationMessage],
    ) -> List[ConversationMessage]:
        """Sanitize incoming messages, enforce zero-audio policy, and apply sliding window."""
        updated = list(existing)
        for msg in incoming:
            if not self.persist_raw_audio:
                for tc in msg.tool_calls:
                    if contains_raw_audio(tc):
                        raise RawAudioStorageError(
                            f"Tool call '{tc.name}' contains raw audio payload forbidden in history."
                        )
            clean_msg = sanitize_conversation_message(
                msg,
                max_chars=self.max_message_chars,
                allow_raw_audio=self.persist_raw_audio,
            )
            updated.append(clean_msg)
        return trim_messages_to_turn_window(updated, self.max_turns)
