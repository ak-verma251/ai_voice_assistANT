"""TTL expiry, periodic cleanup sweeper, explicit session purge, and privacy telemetry."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from pydantic import BaseModel

from ..tools.permission_manager import PermissionManager, SessionIdentity
from .session_store import SessionStore

logger = logging.getLogger("hunarlink.voice.privacy")


class RetentionPurgeResult(BaseModel):
    """Privacy-safe audit summary of a session termination and memory purge."""

    session_id: str
    purged: bool
    reason: str
    purged_turns: int = 0
    had_entities: bool = False
    raw_audio_stored: bool = False
    timestamp: float


class RetentionManager:
    """Coordinates ephemeral retention limits, TTL expiry sweeps, and explicit session deletion."""

    def __init__(
        self,
        *,
        session_store: SessionStore,
        permission_manager: Optional[PermissionManager] = None,
        cleanup_interval_sec: float = 60.0,
        stream_session_closer: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> None:
        self._store = session_store
        self._permission_manager = permission_manager
        self._cleanup_interval_sec = max(1.0, float(cleanup_interval_sec))
        self._stream_closer = stream_session_closer

        self._cleanup_task: Optional[asyncio.Task[None]] = None
        self._total_purged_sessions: int = 0
        self._expired_purged_sessions: int = 0
        self._explicit_deleted_sessions: int = 0
        self._last_sweep_at: Optional[float] = None

    def set_stream_session_closer(
        self,
        closer: Callable[[str], Awaitable[None]],
    ) -> None:
        """Attach runtime callback that closes live WebSocket handlers and wipes audio buffers."""
        self._stream_closer = closer

    async def start(self) -> None:
        """Start periodic TTL expiry sweep task."""
        if self._cleanup_task is not None and not self._cleanup_task.done():
            return
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def aclose(self) -> None:
        """Cancel periodic sweep task cleanly on gateway shutdown."""
        task = self._cleanup_task
        self._cleanup_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _cleanup_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._cleanup_interval_sec)
                expired = self.sweep_expired()
                if expired and self._stream_closer is not None:
                    for sid in expired:
                        try:
                            await self._stream_closer(sid)
                        except Exception as exc:
                            logger.debug("Cleanup stream close skipped for %s: %s", sid, exc)
        except asyncio.CancelledError:
            raise

    def sweep_expired(self) -> List[str]:
        """Synchronously purge all TTL-expired sessions across memory and permission stores."""
        expired_ids = self._store.purge_expired()
        self._last_sweep_at = time.time()
        for sid in expired_ids:
            if self._permission_manager is not None:
                self._permission_manager.clear_session(sid)
            self._total_purged_sessions += 1
            self._expired_purged_sessions += 1
            logger.info("Purged expired voice session session=%s", sid)
        return expired_ids

    async def purge_session(
        self,
        session_id: str,
        *,
        caller_identity: Optional[SessionIdentity] = None,
        resume_token: Optional[str] = None,
        require_owner: bool = False,
        reason: str = "explicit_delete",
        close_stream: bool = True,
    ) -> RetentionPurgeResult:
        """Authorize (when required) and permanently wipe all state associated with `session_id`."""
        self.sweep_expired()
        if require_owner:
            if caller_identity is None:
                caller_identity = SessionIdentity(authenticated=False, role="GUEST", roles=("GUEST",))
            authorized_rec = self._store.authorize_delete_caller(
                session_id,
                caller_identity=caller_identity,
                resume_token=resume_token,
            )
            if authorized_rec is None:
                return RetentionPurgeResult(
                    session_id=session_id,
                    purged=False,
                    reason="not_found_or_expired",
                    timestamp=time.time(),
                )

        if close_stream and self._stream_closer is not None:
            await self._stream_closer(session_id)

        existing = self._store.get_session(session_id, touch=False)
        purged_turns = (
            sum(1 for m in existing.messages if m.role == "user")
            if existing is not None
            else 0
        )
        had_entities = (
            bool(existing.active_entities.to_compact_dict())
            if existing is not None
            else False
        )

        removed = self._store.delete_session(session_id)
        if self._permission_manager is not None:
            self._permission_manager.clear_session(session_id)

        if removed is None:
            return RetentionPurgeResult(
                session_id=session_id,
                purged=False,
                reason="not_found_or_expired",
                timestamp=time.time(),
            )

        self._total_purged_sessions += 1
        self._explicit_deleted_sessions += 1
        logger.info(
            "Explicitly purged voice session session=%s reason=%s turns=%d",
            session_id,
            reason,
            purged_turns,
        )
        return RetentionPurgeResult(
            session_id=session_id,
            purged=True,
            reason=reason,
            purged_turns=purged_turns,
            had_entities=had_entities,
            raw_audio_stored=False,
            timestamp=time.time(),
        )

    def get_privacy_status(self) -> Dict[str, Any]:
        """Return verifiable privacy and retention policy telemetry without exposing user content."""
        self.sweep_expired()
        return {
            "raw_audio_persisted": self._store.persist_raw_audio,
            "session_ttl_sec": self._store.session_ttl_sec,
            "max_history_turns": self._store.max_history_turns,
            "max_sessions": self._store.max_sessions,
            "active_sessions": self._store.active_count,
            "total_purged_sessions": self._total_purged_sessions,
            "expired_purged_sessions": self._expired_purged_sessions,
            "explicit_deleted_sessions": self._explicit_deleted_sessions,
            "last_sweep_at": self._last_sweep_at,
        }
