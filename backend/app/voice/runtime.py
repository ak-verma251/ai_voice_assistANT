"""Runtime container wiring voice provider, brain, memory retention, tools, and audio manager."""

from __future__ import annotations

from typing import Optional, Sequence

from .audio import AudioStreamManager
from .brain import (
    ContextManager,
    ConversationManager,
    GeminiProvider,
    LLMProviderInterface,
    ToolDefinition,
    ToolExecutor,
)
from .config import VoiceSettings, get_voice_settings
from .memory import ContextRetriever, RetentionManager, SessionStore
from .providers import SpeechProviderInterface
from .providers.regional_tts import RegionalTTSProvider
from .providers.sarvam import SarvamSpeechProvider
from .services import LanguageManager
from .tools import (
    HunarLinkServiceAdapter,
    HunarLinkToolRegistry,
    PermissionManager,
    create_default_tool_registry,
)


class VoiceGatewayRuntime:
    """Holds reusable singleton voice services for FastAPI lifespan management."""

    def __init__(
        self,
        *,
        settings: Optional[VoiceSettings] = None,
        speech_provider: Optional[SpeechProviderInterface] = None,
        llm_provider: Optional[LLMProviderInterface] = None,
        service_adapter: Optional[HunarLinkServiceAdapter] = None,
        permission_manager: Optional[PermissionManager] = None,
        tool_registry: Optional[HunarLinkToolRegistry] = None,
        tools: Optional[Sequence[ToolDefinition]] = None,
        tool_executor: Optional[ToolExecutor] = None,
        session_store: Optional[SessionStore] = None,
    ) -> None:
        self.settings = settings or get_voice_settings()
        self.speech_provider: SpeechProviderInterface = (
            speech_provider or SarvamSpeechProvider(settings=self.settings)
        )
        self.regional_tts: Optional[RegionalTTSProvider] = (
            RegionalTTSProvider(settings=self.settings)
            if self.settings.enable_regional_tts_fallback
            else None
        )
        gateway_tts_engines = {}
        if self.regional_tts is not None:
            for code in self.regional_tts.available_languages():
                info = self.regional_tts.describe_language(code)
                if info and info.get("engine"):
                    gateway_tts_engines[code] = str(info["engine"])

        self.language_manager = LanguageManager(
            provider_capabilities=self.speech_provider.get_supported_languages(),
            gateway_tts_engines=gateway_tts_engines,
        )
        self.llm_provider: LLMProviderInterface = (
            llm_provider or GeminiProvider(settings=self.settings)
        )
        self.service_adapter = service_adapter or HunarLinkServiceAdapter(settings=self.settings)
        self.permission_manager = permission_manager or PermissionManager(settings=self.settings)
        if tool_registry is not None:
            self.tool_registry: Optional[HunarLinkToolRegistry] = tool_registry
        elif tools is None and tool_executor is None:
            self.tool_registry = create_default_tool_registry(
                service_adapter=self.service_adapter,
                permission_manager=self.permission_manager,
                settings=self.settings,
            )
        else:
            self.tool_registry = None

        resolved_tools = (
            tools
            if tools is not None
            else (self.tool_registry.get_tool_definitions() if self.tool_registry else None)
        )
        resolved_executor = (
            tool_executor
            if tool_executor is not None
            else (self.tool_registry.execute_tool if self.tool_registry else None)
        )

        self.session_store = session_store or SessionStore(
            session_ttl_sec=self.settings.memory_session_ttl_sec,
            max_sessions=self.settings.memory_max_sessions,
            max_history_turns=self.settings.brain_max_history_turns,
            max_message_chars=self.settings.memory_max_message_chars,
            persist_raw_audio=self.settings.memory_persist_raw_audio,
        )
        self.context_retriever = ContextRetriever(self.session_store)
        self.context_manager = ContextManager(
            max_history_turns=self.settings.brain_max_history_turns,
            session_store=self.session_store,
            context_retriever=self.context_retriever,
        )
        self.retention_manager = RetentionManager(
            session_store=self.session_store,
            permission_manager=self.permission_manager,
            cleanup_interval_sec=self.settings.memory_cleanup_interval_sec,
        )

        self.conversation_manager = ConversationManager(
            llm_provider=self.llm_provider,
            language_manager=self.language_manager,
            context_manager=self.context_manager,
            session_store=self.session_store,
            settings=self.settings,
        )
        self.stream_manager = AudioStreamManager(
            speech_provider=self.speech_provider,
            conversation_manager=self.conversation_manager,
            settings=self.settings,
            tools=resolved_tools,
            tool_executor=resolved_executor,
            permission_manager=self.permission_manager,
            session_store=self.session_store,
            retention_manager=self.retention_manager,
            regional_tts=self.regional_tts,
        )
        self.retention_manager.set_stream_session_closer(self.stream_manager.close_session_stream)

    async def warmup(self) -> dict:
        import asyncio

        await self.retention_manager.start()
        if self.regional_tts is not None:
            llm_res, _ = await asyncio.gather(
                self.llm_provider.warmup(),
                self.regional_tts.warmup(),
            )
            return llm_res
        return await self.llm_provider.warmup()

    async def aclose(self) -> None:
        await self.retention_manager.aclose()
        await self.stream_manager.aclose_all()
        await self.service_adapter.aclose()
        aclose_speech = getattr(self.speech_provider, "aclose", None)
        if callable(aclose_speech):
            await aclose_speech()
        await self.llm_provider.aclose()
