"""Session-isolated ephemeral store binding session_id immutably to caller identity with TTL."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from typing import Callable, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from ..brain.llm_interface import ConversationMessage
from ..services.language_manager import SessionLanguageState
from ..tools.permission_manager import SessionIdentity, ToolPermissionError, VoiceAuthError
from .conversation_history import ActiveEntities, BoundedConversationHistory


def _hash_secret(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class SessionRecord(BaseModel):
    """Isolated ephemeral state belonging exclusively to one session and caller identity."""

    session_id: str
    identity: SessionIdentity
    resume_secret_hash: str
    created_at: float
    last_accessed_at: float
    expires_at: float
    messages: List[ConversationMessage] = Field(default_factory=list)
    active_entities: ActiveEntities = Field(default_factory=ActiveEntities)
    language_state: Optional[SessionLanguageState] = None
    turn_seq: int = 0
    pending_confirmation: Optional[Dict[str, object]] = None


class SessionStore:
    """Thread-safe in-memory session store with immutable ownership, bounded LRU capacity, and TTL."""

    def __init__(
        self,
        *,
        session_ttl_sec: float = 1800.0,
        max_sessions: int = 500,
        max_history_turns: int = 8,
        max_message_chars: int = 4000,
        persist_raw_audio: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_sec = max(1.0, float(session_ttl_sec))
        self._max_sessions = max(2, int(max_sessions))
        self._clock = clock
        self._history_policy = BoundedConversationHistory(
            max_turns=max_history_turns,
            max_message_chars=max_message_chars,
            persist_raw_audio=persist_raw_audio,
        )
        self._sessions: Dict[str, SessionRecord] = {}
        self._lock = threading.RLock()

    @property
    def session_ttl_sec(self) -> float:
        return self._ttl_sec

    @property
    def max_sessions(self) -> int:
        return self._max_sessions

    @property
    def max_history_turns(self) -> int:
        return self._history_policy.max_turns

    @property
    def persist_raw_audio(self) -> bool:
        return self._history_policy.persist_raw_audio

    @property
    def history_policy(self) -> BoundedConversationHistory:
        return self._history_policy

    @property
    def active_count(self) -> int:
        with self._lock:
            self._purge_expired_locked()
            return len(self._sessions)

    def _is_expired(self, record: SessionRecord, now: float) -> bool:
        return now >= record.expires_at

    def _touch(self, record: SessionRecord, now: float) -> None:
        record.last_accessed_at = now
        record.expires_at = now + self._ttl_sec

    def _purge_expired_locked(self) -> List[str]:
        now = self._clock()
        expired_ids = [
            sid for sid, rec in self._sessions.items() if self._is_expired(rec, now)
        ]
        for sid in expired_ids:
            self._sessions.pop(sid, None)
        return expired_ids

    def _evict_if_full_locked(self) -> Optional[str]:
        self._purge_expired_locked()
        if len(self._sessions) < self._max_sessions:
            return None
        oldest_sid = min(
            self._sessions,
            key=lambda sid: self._sessions[sid].last_accessed_at,
        )
        self._sessions.pop(oldest_sid, None)
        return oldest_sid

    @staticmethod
    def _ensure_same_owner(
        record: SessionRecord,
        *,
        caller_identity: Optional[SessionIdentity],
        resume_token: Optional[str] = None,
    ) -> None:
        """Enforce strict single-owner isolation; reject cross-user or unauthorized access."""
        owner = record.identity
        if owner.authenticated and owner.user_id:
            if (
                caller_identity is None
                or not caller_identity.authenticated
                or caller_identity.user_id != owner.user_id
            ):
                raise VoiceAuthError(
                    "Session belongs to another authenticated user.",
                    code="session_access_denied",
                )
            return

        # Guest session protection: authenticated callers must not merge into a guest session,
        # and other guests must present the session's opaque resume token.
        if caller_identity is not None and caller_identity.authenticated:
            raise VoiceAuthError(
                "Authenticated caller cannot resume an anonymous guest session.",
                code="session_access_denied",
            )
        if not resume_token or not hmac.compare_digest(
            _hash_secret(resume_token), record.resume_secret_hash
        ):
            raise VoiceAuthError(
                "Valid resume token required to resume guest session.",
                code="session_access_denied",
            )

    def create_session(
        self,
        *,
        identity: Optional[SessionIdentity] = None,
        session_id: Optional[str] = None,
    ) -> Tuple[SessionRecord, str]:
        """Create and immutably bind a new isolated session record, returning (record, resume_token)."""
        now = self._clock()
        resolved_id = session_id or f"hlv_{uuid.uuid4().hex[:16]}"
        raw_token = secrets.token_urlsafe(24)
        bound_identity = (
            identity.model_copy(update={"session_id": resolved_id})
            if identity is not None
            else SessionIdentity(authenticated=False, role="GUEST", roles=("GUEST",), session_id=resolved_id)
        )
        with self._lock:
            self._evict_if_full_locked()
            record = SessionRecord(
                session_id=resolved_id,
                identity=bound_identity,
                resume_secret_hash=_hash_secret(raw_token),
                created_at=now,
                last_accessed_at=now,
                expires_at=now + self._ttl_sec,
            )
            self._sessions[resolved_id] = record
            return record, raw_token

    def bind_or_resume_session(
        self,
        *,
        identity: SessionIdentity,
        requested_session_id: Optional[str] = None,
        resume_token: Optional[str] = None,
        default_session_id: Optional[str] = None,
    ) -> Tuple[SessionRecord, Optional[str]]:
        """Bind a new session or securely resume an existing session belonging to the same owner.

        Returns `(record, resume_token_or_none_on_resume_without_rotation)` — actually returns the
        current `resume_token` when creating a new session, or `None` if resumed (client already holds
        its token) to avoid overwriting concurrent reconnect handshakes.
        """
        with self._lock:
            self._purge_expired_locked()
            if requested_session_id:
                existing = self._sessions.get(requested_session_id)
                if existing is not None:
                    self._ensure_same_owner(
                        existing,
                        caller_identity=identity,
                        resume_token=resume_token,
                    )
                    self._touch(existing, self._clock())
                    return existing, None

                # Requested ID was expired or deleted: always issue a brand-new isolated session ID
                # so deleted/stale session IDs are never resurrected.
                new_id = (
                    default_session_id
                    if default_session_id and default_session_id != requested_session_id
                    else f"hlv_{uuid.uuid4().hex[:16]}"
                )
                return self.create_session(identity=identity, session_id=new_id)

            new_id = default_session_id or f"hlv_{uuid.uuid4().hex[:16]}"
            if new_id in self._sessions:
                new_id = f"hlv_{uuid.uuid4().hex[:16]}"
            return self.create_session(identity=identity, session_id=new_id)

    def get_or_create_unbound_session(self, session_id: str) -> SessionRecord:
        """Return active session for internal non-HTTP callers, creating an isolated record if absent."""
        now = self._clock()
        with self._lock:
            self._purge_expired_locked()
            existing = self._sessions.get(session_id)
            if existing is not None:
                self._touch(existing, now)
                return existing
            record, _ = self.create_session(session_id=session_id)
            return record

    def get_session(
        self,
        session_id: str,
        *,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
        verify_owner: bool = False,
        touch: bool = True,
    ) -> Optional[SessionRecord]:
        """Fetch an active, non-expired session record if present (and owned if verify_owner=True)."""
        with self._lock:
            self._purge_expired_locked()
            record = self._sessions.get(session_id)
            if record is None:
                return None
            if verify_owner:
                self._ensure_same_owner(
                    record,
                    caller_identity=caller_identity,
                    resume_token=resume_token,
                )
            if touch:
                self._touch(record, self._clock())
            return record

    def authorize_delete_caller(
        self,
        session_id: str,
        *,
        caller_identity: SessionIdentity,
        resume_token: Optional[str] = None,
    ) -> Optional[SessionRecord]:
        """Authorize explicit REST session deletion (`owner` user, `ADMIN`, or valid guest token)."""
        with self._lock:
            self._purge_expired_locked()
            record = self._sessions.get(session_id)
            if record is None:
                return None

            if caller_identity.has_any_role(("ADMIN",)):
                return record

            owner = record.identity
            if owner.authenticated and owner.user_id:
                if not caller_identity.authenticated:
                    raise VoiceAuthError(
                        "Authentication required to delete this voice session.",
                        code="authentication_required",
                    )
                if caller_identity.user_id != owner.user_id:
                    raise ToolPermissionError(
                        "You do not have permission to delete another user's voice session.",
                        code="session_forbidden",
                        required_roles=("OWNER", "ADMIN"),
                    )
                return record

            # Guest-owned session: permit explicit deletion only with matching resume token
            if not resume_token or not hmac.compare_digest(
                _hash_secret(resume_token), record.resume_secret_hash
            ):
                if not caller_identity.authenticated:
                    raise VoiceAuthError(
                        "Authentication or matching session resume token required to delete session.",
                        code="authentication_required",
                    )
                raise ToolPermissionError(
                    "You do not own this guest voice session.",
                    code="session_forbidden",
                )
            return record

    def delete_session(self, session_id: str) -> Optional[SessionRecord]:
        """Immediately remove and wipe all in-memory data for `session_id`."""
        with self._lock:
            record = self._sessions.pop(session_id, None)
            if record is not None:
                record.messages.clear()
                record.pending_confirmation = None
            return record

    def purge_expired(self) -> List[str]:
        """Purge all TTL-expired sessions and return their session IDs."""
        with self._lock:
            return self._purge_expired_locked()

    def clear_all(self) -> int:
        """Delete all stored sessions immediately and return count removed."""
        with self._lock:
            count = len(self._sessions)
            for rec in self._sessions.values():
                rec.messages.clear()
            self._sessions.clear()
            return count
