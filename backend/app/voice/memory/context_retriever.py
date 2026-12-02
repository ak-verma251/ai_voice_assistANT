"""Strictly session-scoped context retriever and entity resolver (zero cross-session leakage)."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from ..brain.llm_interface import ConversationMessage
from ..tools.permission_manager import SessionIdentity
from .conversation_history import ActiveEntities, strip_raw_audio_and_secrets
from .session_store import SessionRecord, SessionStore

EntityKind = Literal["product", "order", "seller", "wholesale_listing", "category"]


class ContextRetriever:
    """Reads and updates conversational turns and active entities within one isolated session."""

    def __init__(self, session_store: SessionStore) -> None:
        self._store = session_store

    @property
    def session_store(self) -> SessionStore:
        return self._store

    def _get_scoped_record(
        self,
        session_id: str,
        *,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
    ) -> Optional[SessionRecord]:
        return self._store.get_session(
            session_id,
            caller_identity=caller_identity,
            resume_token=resume_token,
            verify_owner=caller_identity is not None or resume_token is not None,
            touch=True,
        )

    def get_messages(
        self,
        session_id: str,
        *,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
    ) -> List[ConversationMessage]:
        """Return a shallow copy of bounded conversation history for `session_id` only."""
        record = self._get_scoped_record(
            session_id,
            caller_identity=caller_identity,
            resume_token=resume_token,
        )
        if record is None:
            return []
        return list(record.messages)

    def get_recent_turns(
        self,
        session_id: str,
        *,
        limit_turns: int = 4,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
    ) -> List[ConversationMessage]:
        """Return at most the most recent `limit_turns` user turns from this session."""
        messages = self.get_messages(
            session_id,
            caller_identity=caller_identity,
            resume_token=resume_token,
        )
        limit = max(1, int(limit_turns))
        user_indices = [idx for idx, m in enumerate(messages) if m.role == "user"]
        if len(user_indices) > limit:
            return messages[user_indices[-limit] :]
        return messages

    def get_active_entities(
        self,
        session_id: str,
        *,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return sanitized active entity dict for `session_id` only."""
        record = self._get_scoped_record(
            session_id,
            caller_identity=caller_identity,
            resume_token=resume_token,
        )
        if record is None:
            return {}
        return record.active_entities.to_compact_dict()

    def resolve_entity_reference(
        self,
        session_id: str,
        entity_kind: EntityKind,
        *,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
    ) -> Optional[str]:
        """Resolve anaphoric entity reference (e.g. 'that shawl', 'my last order') inside one session."""
        entities = self.get_active_entities(
            session_id,
            caller_identity=caller_identity,
            resume_token=resume_token,
        )
        mapping = {
            "product": entities.get("last_product_id"),
            "order": entities.get("last_order_id"),
            "seller": entities.get("last_seller_id"),
            "wholesale_listing": entities.get("last_wholesale_listing_id"),
            "category": entities.get("last_category"),
        }
        val = mapping.get(entity_kind)
        return str(val) if val else None

    def append_turn_messages(
        self,
        session_id: str,
        new_messages: List[ConversationMessage],
        *,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
    ) -> None:
        """Validate, strip raw audio/secrets, append, and trim bounded sliding window."""
        if not new_messages:
            return
        if caller_identity is not None or resume_token is not None:
            record = self._get_scoped_record(
                session_id,
                caller_identity=caller_identity,
                resume_token=resume_token,
            )
            if record is None:
                record, _ = self._store.bind_or_resume_session(
                    identity=caller_identity
                    or SessionIdentity(authenticated=False, role="GUEST", roles=("GUEST",)),
                    default_session_id=session_id,
                )
        else:
            record = self._store.get_or_create_unbound_session(session_id)

        record.messages = self._store.history_policy.sanitize_and_append(
            record.messages, new_messages
        )

    def update_entities_from_tool_result(
        self,
        session_id: str,
        tool_name: str,
        result: Dict[str, Any],
    ) -> None:
        """Update session-local entity memory from sanitized tool output."""
        if not isinstance(result, dict):
            return
        sanitized = strip_raw_audio_and_secrets(result)
        record = self._store.get_or_create_unbound_session(session_id)
        ent: ActiveEntities = record.active_entities

        if "product" in sanitized and isinstance(sanitized["product"], dict):
            prod = sanitized["product"]
            ent.last_product_id = str(prod.get("id") or ent.last_product_id or "") or None
            ent.last_product_title = prod.get("title") or ent.last_product_title
            ent.last_category = prod.get("category") or ent.last_category
        elif (
            "products" in sanitized
            and isinstance(sanitized["products"], list)
            and sanitized["products"]
        ):
            first = sanitized["products"][0]
            if isinstance(first, dict):
                ent.last_product_id = str(first.get("id") or "") or ent.last_product_id
                ent.last_product_title = first.get("title") or ent.last_product_title
                ent.last_category = first.get("category") or ent.last_category
            ent.recent_product_ids = [
                str(p.get("id"))
                for p in sanitized["products"][:5]
                if isinstance(p, dict) and p.get("id")
            ]

        if "order_id" in sanitized and sanitized["order_id"]:
            ent.last_order_id = str(sanitized["order_id"])
        elif (
            "order" in sanitized
            and isinstance(sanitized["order"], dict)
            and sanitized["order"].get("id")
        ):
            ent.last_order_id = str(sanitized["order"]["id"])

        if "category" in sanitized and sanitized["category"]:
            ent.last_category = str(sanitized["category"])
        if "listing_id" in sanitized and sanitized["listing_id"]:
            ent.last_wholesale_listing_id = str(sanitized["listing_id"])
        if "seller_id" in sanitized and sanitized["seller_id"]:
            ent.last_seller_id = str(sanitized["seller_id"])

        if tool_name == "create_wholesale_enquiry" and sanitized.get("success"):
            record.pending_confirmation = None
