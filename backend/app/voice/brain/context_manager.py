"""Session-scoped conversation context wrapper delegating to isolated Phase 8 memory stores."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from ..memory.context_retriever import ContextRetriever
from ..memory.conversation_history import ActiveEntities
from ..memory.session_store import SessionStore
from .llm_interface import ConversationMessage


class SessionBrainState(BaseModel):
    """Snapshot view of an isolated per-session conversational state."""

    session_id: str
    messages: List[ConversationMessage] = Field(default_factory=list)
    active_entities: ActiveEntities = Field(default_factory=ActiveEntities)
    pending_confirmation: Optional[Dict[str, Any]] = None


class ContextManager:
    """Maintains bounded, strictly session-isolated conversation context for Gemini."""

    def __init__(
        self,
        *,
        max_history_turns: int = 8,
        session_store: Optional[SessionStore] = None,
        context_retriever: Optional[ContextRetriever] = None,
    ) -> None:
        self._session_store = session_store or SessionStore(max_history_turns=max(1, max_history_turns))
        self._retriever = context_retriever or ContextRetriever(self._session_store)

    @property
    def session_store(self) -> SessionStore:
        return self._session_store

    @property
    def context_retriever(self) -> ContextRetriever:
        return self._retriever

    def get_or_create_session(self, session_id: str) -> SessionBrainState:
        record = self._session_store.get_or_create_unbound_session(session_id)
        return SessionBrainState(
            session_id=record.session_id,
            messages=list(record.messages),
            active_entities=record.active_entities.model_copy(deep=True),
            pending_confirmation=record.pending_confirmation,
        )

    def get_history(self, session_id: str) -> List[ConversationMessage]:
        """Return a shallow copy of bounded conversation turns for a session."""
        return self._retriever.get_messages(session_id)

    def get_active_entities(self, session_id: str) -> Dict[str, Any]:
        return self._retriever.get_active_entities(session_id)

    def append_turn_messages(
        self,
        session_id: str,
        new_messages: List[ConversationMessage],
    ) -> None:
        """Append sanitized turn messages and enforce bounded window + zero-audio policy."""
        self._retriever.append_turn_messages(session_id, new_messages)

    def update_entities_from_tool_result(
        self,
        session_id: str,
        tool_name: str,
        result: Dict[str, Any],
    ) -> None:
        """Track recently returned product, order, or wholesale IDs for follow-up turns."""
        self._retriever.update_entities_from_tool_result(session_id, tool_name, result)

    def clear_session(self, session_id: str) -> None:
        self._session_store.delete_session(session_id)
