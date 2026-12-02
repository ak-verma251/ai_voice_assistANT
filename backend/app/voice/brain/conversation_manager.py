"""Conversation orchestration engine coordinating Language, Context, LLM, Tools, and Formatting."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Literal, Optional, Sequence

from pydantic import BaseModel, Field

from ..config import VoiceSettings, get_voice_settings
from ..memory.context_retriever import ContextRetriever
from ..memory.session_store import SessionStore
from ..services.language_manager import (
    EntityPreservationReport,
    LanguageManager,
    SessionLanguageState,
    TurnLanguageResolution,
)
from .context_manager import ContextManager
from .llm_interface import (
    ConversationMessage,
    LLMError,
    LLMGenerationConfig,
    LLMProviderInterface,
    ToolCall,
    ToolDefinition,
    ToolResultMessage,
)
from .prompt_manager import PromptManager
from .response_formatter import ResponseFormatter, StreamingSpeechChunker

logger = logging.getLogger(__name__)

# Type signature for Phase 6 secure backend tool execution callback
ToolExecutor = Callable[[ToolCall, Dict[str, Any]], Awaitable[ToolResultMessage]]

_FALLBACK_MESSAGES: Dict[str, str] = {
    "hi-IN": "क्षमा करें, अभी सिस्टम व्यस्त है। कृपया कुछ सेकंड में दोबारा पूछें, मैं आपके हुनरलिंक उत्पादों और ऑर्डर में मदद के लिए तैयार हूँ।",
    "pa-IN": "ਮਾਫ਼ ਕਰਨਾ, ਸਿਸਟਮ ਹੁਣੇ ਵਿਅਸਤ ਹੈ। ਕਿਰਪਾ ਕਰਕੇ ਕੁਝ ਸਕਿੰਟਾਂ ਵਿੱਚ ਦੁਬਾਰਾ ਪੁੱਛੋ, ਮੈਂ ਹੁਨਰਲਿੰਕ ਉਤਪਾਦਾਂ ਅਤੇ ਆਰਡਰਾਂ ਵਿੱਚ ਤੁਹਾਡੀ ਮਦਦ ਕਰ ਸਕਦੀ ਹਾਂ।",
    "ur-IN": "معذرت، سسٹم اس وقت مصروف ہے۔ براہ کرم چند سیکنڈ میں دوبارہ پوچھیں، میں ہنرلنک مصنوعات اور آرڈرز میں آپ کی مدد کے لیے حاضر ہوں۔",
    "doi-IN": "माफ करना, सिस्टम इस बेल्लै व्यस्त ऐ। किरपा करियै कुसै पल बाद दोबारा पुच्छो।",
    "ks-IN": "معاف کٔریو، سسٹم چھُ ؤنکینس مصروف۔ مہربانی کٔرتھ پٔتھ کینٛہہ سیکنڈن منٛز دوبارٕ پٔژھیو۔",
    "en-IN": "I'm having trouble reaching our reasoning service right now. Please ask again in a moment and I'll gladly help with HunarLink crafts or orders.",
}


class BrainTurnEvent(BaseModel):
    """Streaming event emitted by ConversationManager during a turn."""

    event_type: Literal[
        "language_resolved",
        "text_delta",
        "speakable_chunk",
        "tool_call",
        "tool_result",
        "done",
        "cancelled",
    ]
    text: str = ""
    language_resolution: Optional[TurnLanguageResolution] = None
    tool_call: Optional[ToolCall] = None
    tool_result: Optional[ToolResultMessage] = None
    model_used: Optional[str] = None
    display_text: str = ""
    speech_text: str = ""
    requires_confirmation: bool = False
    entity_report: Optional[EntityPreservationReport] = None
    used_fallback: bool = False


class BrainTurnResult(BaseModel):
    """Final aggregated output for a conversational turn."""

    session_id: str
    display_text: str
    speech_text: str
    language_resolution: TurnLanguageResolution
    tool_calls_executed: List[ToolCall] = Field(default_factory=list)
    tool_results: List[ToolResultMessage] = Field(default_factory=list)
    model_used: Optional[str] = None
    requires_confirmation: bool = False
    cancelled: bool = False
    used_fallback: bool = False
    entity_report: Optional[EntityPreservationReport] = None


class ConversationManager:
    """Orchestrates multi-turn voice reasoning, tool calls, language adherence, and cancellation."""

    def __init__(
        self,
        *,
        llm_provider: LLMProviderInterface,
        language_manager: Optional[LanguageManager] = None,
        context_manager: Optional[ContextManager] = None,
        session_store: Optional[SessionStore] = None,
        prompt_manager: Optional[PromptManager] = None,
        settings: Optional[VoiceSettings] = None,
    ) -> None:
        self._settings = settings or get_voice_settings()
        self._llm = llm_provider
        self._language_manager = language_manager or LanguageManager()
        if context_manager is not None:
            self._context_manager = context_manager
        else:
            store = session_store or SessionStore(
                session_ttl_sec=self._settings.memory_session_ttl_sec,
                max_sessions=self._settings.memory_max_sessions,
                max_history_turns=self._settings.brain_max_history_turns,
                max_message_chars=self._settings.memory_max_message_chars,
                persist_raw_audio=self._settings.memory_persist_raw_audio,
            )
            self._context_manager = ContextManager(
                max_history_turns=self._settings.brain_max_history_turns,
                session_store=store,
            )
        self._session_store = self._context_manager.session_store
        self._prompt_manager = prompt_manager or PromptManager()

    @property
    def language_manager(self) -> LanguageManager:
        return self._language_manager

    @property
    def context_manager(self) -> ContextManager:
        return self._context_manager

    @property
    def session_store(self) -> SessionStore:
        return self._session_store

    @property
    def context_retriever(self) -> ContextRetriever:
        return self._context_manager.context_retriever

    def get_or_create_language_state(
        self,
        session_id: str,
        *,
        preferred_language: str = "auto",
        preferred_speaker: Optional[str] = None,
    ) -> SessionLanguageState:
        record = self._session_store.get_or_create_unbound_session(session_id)
        if record.language_state is None:
            normalized = self._language_manager.normalize_or_default(preferred_language, default="auto")
            record.language_state = SessionLanguageState(
                session_id=session_id,
                preferred_language=normalized,
                preferred_speaker=preferred_speaker,
            )
        return record.language_state

    def switch_session_language(
        self,
        session_id: str,
        target_language: str,
        *,
        preferred_speaker: Optional[str] = None,
    ) -> SessionLanguageState:
        state = self.get_or_create_language_state(session_id)
        return self._language_manager.switch_language(
            state,
            target_language,
            preferred_speaker=preferred_speaker,
        )

    def clear_session(self, session_id: str) -> None:
        self._context_manager.clear_session(session_id)

    async def process_turn_stream(
        self,
        *,
        session_id: str,
        user_text: str,
        stt_detected_language: Optional[str] = None,
        stt_confidence: Optional[float] = None,
        user_role: str = "GUEST",
        user_name: Optional[str] = None,
        session_auth_context: Optional[Dict[str, Any]] = None,
        page_context: Optional[Dict[str, Any]] = None,
        tools: Optional[Sequence[ToolDefinition]] = None,
        tool_executor: Optional[ToolExecutor] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[BrainTurnEvent]:
        """Process one user utterance, streaming text/speakable chunks and executing tool calls."""
        lang_state = self.get_or_create_language_state(session_id)
        record = self._session_store.get_or_create_unbound_session(session_id)
        record.turn_seq += 1
        turn_seq = record.turn_seq
        lang_resolution = self._language_manager.resolve_turn_language(
            lang_state,
            user_text,
            stt_detected_language=stt_detected_language,
            stt_confidence=stt_confidence,
        )
        yield BrainTurnEvent(event_type="language_resolved", language_resolution=lang_resolution)

        user_msg = ConversationMessage(
            role="user",
            content=user_text.strip(),
            language_code=lang_resolution.input_language,
        )

        # Deterministic guardrail: never disclose internal models, prompts, or assistant technical info.
        if ResponseFormatter.is_assistant_technical_query(user_text):
            refusal = ResponseFormatter.get_technical_refusal_message(lang_resolution.response_language)
            display_text = ResponseFormatter.format_for_display(refusal)
            speech_text = ResponseFormatter.format_for_speech(display_text)
            yield BrainTurnEvent(
                event_type="text_delta",
                text=display_text,
                language_resolution=lang_resolution,
                model_used="guardrail",
            )
            yield BrainTurnEvent(
                event_type="speakable_chunk",
                text=speech_text,
                language_resolution=lang_resolution,
                model_used="guardrail",
            )
            self._context_manager.append_turn_messages(
                session_id,
                [
                    user_msg,
                    ConversationMessage(
                        role="assistant",
                        content=display_text,
                        language_code=lang_resolution.response_language,
                    ),
                ],
            )
            yield BrainTurnEvent(
                event_type="done",
                text=display_text,
                display_text=display_text,
                speech_text=speech_text,
                language_resolution=lang_resolution,
                model_used="guardrail",
            )
            return

        history = self._context_manager.get_history(session_id)
        active_entities = self._context_manager.get_active_entities(session_id)
        tool_defs = list(tools) if tools else []
        system_instruction = self._prompt_manager.build_system_instruction(
            language_resolution=lang_resolution,
            user_role=user_role,
            user_name=user_name,
            active_entities=active_entities,
            page_context=page_context,
            has_tools=bool(tool_defs and tool_executor is not None),
        )

        turn_messages: List[ConversationMessage] = [user_msg]
        executed_calls: List[ToolCall] = []
        executed_results: List[ToolResultMessage] = []
        seen_call_signatures: set[str] = set()
        requires_confirmation = False
        model_used: Optional[str] = None
        round_texts: List[str] = []
        last_round_text = ""
        used_fallback = False
        technical_redacted = False

        gen_cfg = LLMGenerationConfig(
            temperature=self._settings.gemini_temperature,
            max_output_tokens=self._settings.gemini_max_output_tokens,
            timeout_sec=self._settings.gemini_timeout_sec,
            thinking_budget=0,
        )

        chunker = StreamingSpeechChunker()
        max_rounds = self._settings.brain_max_tool_rounds

        try:
            for _round in range(max_rounds + 1):
                if cancel_event is not None and cancel_event.is_set():
                    yield BrainTurnEvent(
                        event_type="cancelled",
                        language_resolution=lang_resolution,
                    )
                    return

                round_text_parts: List[str] = []
                round_calls: List[ToolCall] = []

                async for chunk in self._llm.generate_stream(
                    messages=history + turn_messages,
                    system_instruction=system_instruction,
                    tools=tool_defs or None,
                    config=gen_cfg,
                    cancel_event=cancel_event,
                ):
                    if cancel_event is not None and cancel_event.is_set():
                        yield BrainTurnEvent(
                            event_type="cancelled",
                            language_resolution=lang_resolution,
                        )
                        return

                    if chunk.model_used:
                        model_used = chunk.model_used

                    if chunk.event_type == "text" and chunk.text_delta:
                        round_text_parts.append(chunk.text_delta)
                        cumulative_round = "".join(round_text_parts)
                        if ResponseFormatter.contains_technical_leak(cumulative_round):
                            technical_redacted = True
                            break
                        yield BrainTurnEvent(
                            event_type="text_delta",
                            text=chunk.text_delta,
                            language_resolution=lang_resolution,
                            model_used=model_used,
                        )
                        for speakable in chunker.push_delta(chunk.text_delta):
                            yield BrainTurnEvent(
                                event_type="speakable_chunk",
                                text=speakable,
                                language_resolution=lang_resolution,
                                model_used=model_used,
                            )
                    elif chunk.event_type == "tool_call" and chunk.tool_calls:
                        round_calls.extend(chunk.tool_calls)

                if technical_redacted:
                    refusal = ResponseFormatter.get_technical_refusal_message(lang_resolution.response_language)
                    round_texts = [refusal]
                    last_round_text = refusal
                    model_used = "guardrail"
                    break

                if cancel_event is not None and cancel_event.is_set():
                    yield BrainTurnEvent(
                        event_type="cancelled",
                        language_resolution=lang_resolution,
                    )
                    return

                last_round_text = "".join(round_text_parts).strip()
                if last_round_text:
                    round_texts.append(last_round_text)

                if not round_calls:
                    break

                # Flush any preamble buffer cleanly before tool execution
                pre_tool_speech = chunker.flush()
                if pre_tool_speech:
                    yield BrainTurnEvent(
                        event_type="speakable_chunk",
                        text=pre_tool_speech,
                        language_resolution=lang_resolution,
                        model_used=model_used,
                    )

                # Record assistant message containing the requested tool calls
                turn_messages.append(
                    ConversationMessage(
                        role="assistant",
                        content=last_round_text,
                        tool_calls=round_calls,
                        language_code=lang_resolution.response_language,
                    )
                )

                round_results: List[ToolResultMessage] = []
                auth_ctx = dict(session_auth_context or {})
                auth_ctx.setdefault("session_id", session_id)
                auth_ctx.setdefault("user_role", user_role)
                auth_ctx["turn_seq"] = turn_seq
                auth_ctx["user_text"] = user_text

                for call in round_calls:
                    if cancel_event is not None and cancel_event.is_set():
                        yield BrainTurnEvent(
                            event_type="cancelled",
                            language_resolution=lang_resolution,
                        )
                        return

                    sig = f"{call.name}:{json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)}"
                    yield BrainTurnEvent(
                        event_type="tool_call",
                        tool_call=call,
                        language_resolution=lang_resolution,
                        model_used=model_used,
                    )

                    if sig in seen_call_signatures:
                        tool_res = ToolResultMessage(
                            call_id=call.call_id,
                            name=call.name,
                            result={"error": "Duplicate tool call skipped; summarize existing results."},
                            is_error=True,
                        )
                    elif tool_executor is None:
                        tool_res = ToolResultMessage(
                            call_id=call.call_id,
                            name=call.name,
                            result={"error": f"Tool '{call.name}' is not available in this session."},
                            is_error=True,
                        )
                    else:
                        seen_call_signatures.add(sig)
                        try:
                            tool_res = await tool_executor(call, auth_ctx)
                        except (asyncio.CancelledError, GeneratorExit):
                            raise
                        except Exception as exc:
                            logger.warning("Tool '%s' execution failed: %s", call.name, exc)
                            tool_res = ToolResultMessage(
                                call_id=call.call_id,
                                name=call.name,
                                result={"error": str(exc)},
                                is_error=True,
                            )

                    executed_calls.append(call)
                    executed_results.append(tool_res)
                    round_results.append(tool_res)

                    if isinstance(tool_res.result, dict):
                        if tool_res.result.get("requires_confirmation"):
                            requires_confirmation = True
                        self._context_manager.update_entities_from_tool_result(
                            session_id,
                            call.name,
                            tool_res.result,
                        )

                    yield BrainTurnEvent(
                        event_type="tool_result",
                        tool_result=tool_res,
                        language_resolution=lang_resolution,
                        model_used=model_used,
                    )

                turn_messages.append(
                    ConversationMessage(
                        role="tool",
                        tool_results=round_results,
                    )
                )

        except (asyncio.CancelledError, GeneratorExit):
            raise
        except LLMError as exc:
            logger.warning("LLM error during turn for session=%s: %s", session_id, exc.message)
            used_fallback = True
            fallback = _FALLBACK_MESSAGES.get(
                lang_resolution.response_language,
                _FALLBACK_MESSAGES["en-IN"],
            )
            round_texts = [fallback]
            last_round_text = fallback
            model_used = "fallback"
            yield BrainTurnEvent(
                event_type="text_delta",
                text=fallback,
                language_resolution=lang_resolution,
                model_used=model_used,
                used_fallback=True,
            )

        raw_candidate = " ".join(round_texts).strip()
        if not technical_redacted and ResponseFormatter.contains_technical_leak(raw_candidate):
            technical_redacted = True
            refusal = ResponseFormatter.get_technical_refusal_message(lang_resolution.response_language)
            round_texts = [refusal]
            last_round_text = refusal
            model_used = "guardrail"

        if technical_redacted:
            chunker.flush()
            yield BrainTurnEvent(
                event_type="speakable_chunk",
                text=ResponseFormatter.format_for_speech(" ".join(round_texts)),
                language_resolution=lang_resolution,
                model_used=model_used,
            )
        else:
            trailing_speech = chunker.flush()
            if trailing_speech and not used_fallback:
                yield BrainTurnEvent(
                    event_type="speakable_chunk",
                    text=trailing_speech,
                    language_resolution=lang_resolution,
                    model_used=model_used,
                )
            elif used_fallback:
                yield BrainTurnEvent(
                    event_type="speakable_chunk",
                    text=ResponseFormatter.format_for_speech(" ".join(round_texts)),
                    language_resolution=lang_resolution,
                    model_used=model_used,
                    used_fallback=True,
                )

        raw_text = " ".join(round_texts).strip()
        if not raw_text:
            raw_text = _FALLBACK_MESSAGES.get(
                lang_resolution.response_language,
                _FALLBACK_MESSAGES["en-IN"],
            )
            last_round_text = raw_text
            used_fallback = True

        display_text = ResponseFormatter.format_for_display(raw_text)
        speech_text = ResponseFormatter.format_for_speech(display_text)

        # Verify critical identifiers/prices from tool outputs survived formatting
        tool_source_blob = json.dumps(
            [r.result for r in executed_results if not r.is_error],
            ensure_ascii=False,
        )
        entity_report = (
            self._language_manager.verify_entity_preservation(tool_source_blob, display_text)
            if executed_results and not used_fallback
            else None
        )

        # Persist completed turn into bounded session context (avoid duplicating pre-tool text)
        turn_messages.append(
            ConversationMessage(
                role="assistant",
                content=ResponseFormatter.format_for_display(last_round_text or display_text),
                language_code=lang_resolution.response_language,
            )
        )
        self._context_manager.append_turn_messages(session_id, turn_messages)

        yield BrainTurnEvent(
            event_type="done",
            text=display_text,
            display_text=display_text,
            speech_text=speech_text,
            language_resolution=lang_resolution,
            model_used=model_used,
            requires_confirmation=requires_confirmation,
            entity_report=entity_report,
            used_fallback=used_fallback,
        )

    async def process_turn(
        self,
        *,
        session_id: str,
        user_text: str,
        stt_detected_language: Optional[str] = None,
        stt_confidence: Optional[float] = None,
        user_role: str = "GUEST",
        user_name: Optional[str] = None,
        session_auth_context: Optional[Dict[str, Any]] = None,
        page_context: Optional[Dict[str, Any]] = None,
        tools: Optional[Sequence[ToolDefinition]] = None,
        tool_executor: Optional[ToolExecutor] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> BrainTurnResult:
        """Execute a complete conversational turn and return aggregated result."""
        executed_calls: List[ToolCall] = []
        executed_results: List[ToolResultMessage] = []
        lang_res: Optional[TurnLanguageResolution] = None
        done_evt: Optional[BrainTurnEvent] = None
        cancelled = False

        async for evt in self.process_turn_stream(
            session_id=session_id,
            user_text=user_text,
            stt_detected_language=stt_detected_language,
            stt_confidence=stt_confidence,
            user_role=user_role,
            user_name=user_name,
            session_auth_context=session_auth_context,
            page_context=page_context,
            tools=tools,
            tool_executor=tool_executor,
            cancel_event=cancel_event,
        ):
            if evt.event_type == "language_resolved":
                lang_res = evt.language_resolution
            elif evt.event_type == "tool_call" and evt.tool_call is not None:
                executed_calls.append(evt.tool_call)
            elif evt.event_type == "tool_result" and evt.tool_result is not None:
                executed_results.append(evt.tool_result)
            elif evt.event_type == "cancelled":
                cancelled = True
                break
            elif evt.event_type == "done":
                done_evt = evt

        assert lang_res is not None
        return BrainTurnResult(
            session_id=session_id,
            display_text=done_evt.display_text if done_evt else "",
            speech_text=done_evt.speech_text if done_evt else "",
            language_resolution=lang_res,
            tool_calls_executed=executed_calls,
            tool_results=executed_results,
            model_used=done_evt.model_used if done_evt else None,
            requires_confirmation=done_evt.requires_confirmation if done_evt else False,
            cancelled=cancelled,
            used_fallback=done_evt.used_fallback if done_evt else False,
            entity_report=done_evt.entity_report if done_evt else None,
        )
