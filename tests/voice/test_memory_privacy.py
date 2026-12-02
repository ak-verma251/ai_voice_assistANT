"""Phase 8 tests for conversation memory isolation, bounded history, TTL retention, and zero-raw-audio privacy."""

from __future__ import annotations

from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from backend.app.main import create_voice_app
from backend.app.voice.audio import AudioChunkManager, encode_hlva_frame
from backend.app.voice.brain import ConversationMessage, ToolCall, ToolResultMessage
from backend.app.voice.config import VoiceSettings
from backend.app.voice.memory import (
    BoundedConversationHistory,
    ContextRetriever,
    RawAudioStorageError,
    RetentionManager,
    SessionStore,
    contains_raw_audio,
    enforce_no_raw_audio,
)
from backend.app.voice.providers.base import StreamingTranscriptEvent
from backend.app.voice.runtime import VoiceGatewayRuntime
from backend.app.voice.tools import PermissionManager, SessionIdentity, VoiceAuthError
from tests.voice.test_audio_engine import FakeLLM, FakeSpeechProvider, _sine_pcm16


def _phase8_settings(*, ttl_sec: float = 120.0, max_sessions: int = 10) -> VoiceSettings:
    return VoiceSettings(
        sarvam_api_key=SecretStr("test-sarvam-key"),
        gemini_api_key=SecretStr("test-gemini-key"),
        jwt_secret_key=SecretStr("phase8-test-jwt-secret-key-at-least-32-chars!!"),
        memory_session_ttl_sec=ttl_sec,
        memory_max_sessions=max_sessions,
        memory_persist_raw_audio=False,
    )


def _mint_user_jwt(settings: VoiceSettings, *, user_id: str, role: str = "CUSTOMER") -> str:
    return PermissionManager(settings=settings).issue_jwt(
        user_id=user_id,
        roles=[role],
        display_name=f"User {user_id}",
    )


def test_session_store_immutable_ownership_and_cross_user_isolation() -> None:
    store = SessionStore(session_ttl_sec=300.0, max_sessions=20)
    id_a = SessionIdentity(authenticated=True, user_id="cust_a", role="CUSTOMER", roles=("CUSTOMER",))
    id_b = SessionIdentity(authenticated=True, user_id="cust_b", role="CUSTOMER", roles=("CUSTOMER",))
    guest_1 = SessionIdentity(authenticated=False, role="GUEST", roles=("GUEST",))

    rec_a, _ = store.bind_or_resume_session(identity=id_a)
    retriever = ContextRetriever(store)
    retriever.append_turn_messages(
        rec_a.session_id,
        [ConversationMessage(role="user", content="My Pashmina order HL-ORD-77")],
        caller_identity=id_a,
    )
    retriever.update_entities_from_tool_result(
        rec_a.session_id,
        "check_order_status",
        {"order_id": "HL-ORD-77"},
    )

    # Cross-user and guest resume attempts must fail immediately
    with pytest.raises(VoiceAuthError) as exc_b:
        store.bind_or_resume_session(identity=id_b, requested_session_id=rec_a.session_id)
    assert exc_b.value.code == "session_access_denied"

    with pytest.raises(VoiceAuthError):
        store.bind_or_resume_session(identity=guest_1, requested_session_id=rec_a.session_id)

    # Same user resumes cleanly; different user gets completely separate session
    resumed_a, _ = store.bind_or_resume_session(identity=id_a, requested_session_id=rec_a.session_id)
    assert resumed_a.session_id == rec_a.session_id
    assert len(retriever.get_messages(rec_a.session_id, caller_identity=id_a)) == 1
    assert retriever.resolve_entity_reference(rec_a.session_id, "order", caller_identity=id_a) == "HL-ORD-77"

    rec_b, _ = store.bind_or_resume_session(identity=id_b)
    assert rec_b.session_id != rec_a.session_id
    assert retriever.get_messages(rec_b.session_id, caller_identity=id_b) == []
    assert retriever.get_active_entities(rec_b.session_id, caller_identity=id_b) == {}

    # Guest session requires matching resume_token and cannot be attached by authenticated caller
    rec_g, guest_token = store.bind_or_resume_session(identity=guest_1)
    assert guest_token is not None
    with pytest.raises(VoiceAuthError):
        store.bind_or_resume_session(identity=guest_1, requested_session_id=rec_g.session_id)
    with pytest.raises(VoiceAuthError):
        store.bind_or_resume_session(
            identity=guest_1, requested_session_id=rec_g.session_id, resume_token="wrong-token"
        )
    with pytest.raises(VoiceAuthError):
        store.bind_or_resume_session(
            identity=id_a, requested_session_id=rec_g.session_id, resume_token=guest_token
        )
    resumed_g, _ = store.bind_or_resume_session(
        identity=guest_1, requested_session_id=rec_g.session_id, resume_token=guest_token
    )
    assert resumed_g.session_id == rec_g.session_id


def test_ttl_expiry_deterministic_eviction_and_lru_bounds() -> None:
    fake_now = [1000.0]
    store = SessionStore(
        session_ttl_sec=60.0,
        max_sessions=3,
        clock=lambda: fake_now[0],
    )
    id_a = SessionIdentity(authenticated=True, user_id="u1", role="CUSTOMER", roles=("CUSTOMER",))
    rec1, _ = store.bind_or_resume_session(identity=id_a)
    retriever = ContextRetriever(store)
    retriever.append_turn_messages(
        rec1.session_id,
        [ConversationMessage(role="user", content="Ephemeral secret turn")],
        caller_identity=id_a,
    )

    # Just before TTL: still alive and sliding window extends TTL on touch
    fake_now[0] = 1059.0
    assert len(retriever.get_messages(rec1.session_id, caller_identity=id_a)) == 1

    # Past extended TTL (1059 + 60 = 1119): auto-purged & resume mints brand-new ID
    fake_now[0] = 1120.0
    assert store.active_count == 0
    assert store.get_session(rec1.session_id) is None
    reconnected, _ = store.bind_or_resume_session(identity=id_a, requested_session_id=rec1.session_id)
    assert reconnected.session_id != rec1.session_id
    assert reconnected.messages == []

    # Bounded LRU capacity evicts least recently touched session
    r1, _ = store.create_session(identity=id_a)
    fake_now[0] += 1.0
    r2, _ = store.create_session(identity=id_a)
    fake_now[0] += 1.0
    r3, _ = store.create_session(identity=id_a)
    fake_now[0] += 1.0
    store.get_session(r1.session_id, touch=True)  # r2 is now oldest touched
    fake_now[0] += 1.0
    r4, _ = store.create_session(identity=id_a)

    assert store.active_count == 3
    assert store.get_session(r2.session_id, touch=False) is None
    assert store.get_session(r1.session_id, touch=False) is not None
    assert store.get_session(r3.session_id, touch=False) is not None
    assert store.get_session(r4.session_id, touch=False) is not None


def test_zero_raw_audio_storage_and_secret_redaction_invariant() -> None:
    history_mgr = BoundedConversationHistory(max_turns=2, max_message_chars=500, persist_raw_audio=False)

    # Raw audio data URI in text must raise RawAudioStorageError
    with pytest.raises(RawAudioStorageError):
        history_mgr.sanitize_and_append(
            [],
            [ConversationMessage(role="user", content="data:audio/wav;base64,UklGRg==")],
        )

    # Raw audio bytes inside tool call arguments must raise RawAudioStorageError
    with pytest.raises(RawAudioStorageError):
        history_mgr.sanitize_and_append(
            [],
            [
                ConversationMessage(
                    role="assistant",
                    tool_calls=[ToolCall(call_id="c1", name="x", arguments={"pcm_bytes": b"\x00\x01"})],
                )
            ],
        )

    # Tool outputs strip raw audio keys & redact secrets, while keeping Gemini thought_signature
    sig = b"gemini-thought-sig-token"
    stored = history_mgr.sanitize_and_append(
        [],
        [
            ConversationMessage(role="user", content="Turn 1"),
            ConversationMessage(
                role="assistant",
                tool_calls=[ToolCall(call_id="c1", name="get_order", arguments={"order_id": "HL-ORD-1"}, thought_signature=sig)],
            ),
            ConversationMessage(
                role="tool",
                tool_results=[
                    ToolResultMessage(
                        call_id="c1",
                        name="get_order",
                        result={"order_id": "HL-ORD-1", "audio_b64": "AAAA", "auth_token": "secret-jwt"},
                    )
                ],
            ),
            ConversationMessage(role="assistant", content="Order HL-ORD-1 is shipped."),
            ConversationMessage(role="user", content="Turn 2"),
            ConversationMessage(role="assistant", content="Ok"),
            ConversationMessage(role="user", content="Turn 3"),
            ConversationMessage(role="assistant", content="Done"),
        ],
    )
    # Sliding window max_turns=2 keeps Turn 2 & Turn 3 (starts cleanly on role=='user')
    assert stored[0].role == "user"
    assert [m.content for m in stored if m.role == "user"] == ["Turn 2", "Turn 3"]
    assert enforce_no_raw_audio(stored) is None

    # Validate sanitization of Turn 1 tool results independently
    sanitized_t1 = history_mgr.sanitize_and_append(
        [],
        [
            ConversationMessage(
                role="tool",
                tool_results=[
                    ToolResultMessage(
                        call_id="c1",
                        name="get_order",
                        result={"order_id": "HL-ORD-1", "raw_audio": "XYZ", "api_key": "sk-123"},
                    )
                ],
            )
        ],
    )
    tr_result = sanitized_t1[0].tool_results[0].result
    assert "raw_audio" not in tr_result
    assert tr_result["api_key"] == "[REDACTED]"
    assert not contains_raw_audio(sanitized_t1)

    # Ephemeral PCM turn buffer wipes cleanly
    chunk_mgr = AudioChunkManager()
    chunk_mgr.append_chunk(b"\x10\x20" * 160)
    assert chunk_mgr.buffered_bytes == 320
    pcm = chunk_mgr.get_turn_pcm_and_clear()
    assert len(pcm) == 320
    assert chunk_mgr.buffered_bytes == 0


def test_retention_manager_sweeps_memory_and_pending_confirmations() -> None:
    fake_now = [500.0]
    settings = _phase8_settings(ttl_sec=30.0)
    store = SessionStore(session_ttl_sec=30.0, clock=lambda: fake_now[0])
    perms = PermissionManager(settings=settings)
    retention = RetentionManager(session_store=store, permission_manager=perms)
    retriever = ContextRetriever(store)

    id_buyer = SessionIdentity(authenticated=True, user_id="buyer_9", role="WHOLESALE_BUYER", roles=("WHOLESALE_BUYER",))
    rec, _ = store.bind_or_resume_session(identity=id_buyer)
    retriever.append_turn_messages(
        rec.session_id,
        [ConversationMessage(role="user", content="Create bulk enquiry")],
        caller_identity=id_buyer,
    )
    perms.arm_confirmation(
        session_id=rec.session_id,
        tool_name="create_wholesale_enquiry",
        validated_args={"listing_id": "ws-1", "quantity": 25},
        summary="25 units",
        turn_seq=1,
    )

    fake_now[0] = 535.0
    purged_ids = retention.sweep_expired()
    assert purged_ids == [rec.session_id]
    assert store.active_count == 0
    # Pending confirmation was also cleared with the session
    followup_gate = perms.check_or_request_confirmation(
        session_id=rec.session_id,
        tool_name="create_wholesale_enquiry",
        validated_args={"listing_id": "ws-1", "quantity": 25},
        summary="25 units",
        auth_context={"turn_seq": 2, "user_text": "Yes, confirm"},
    )
    assert followup_gate is not None
    assert followup_gate["requires_confirmation"] is True

    policy = retention.get_privacy_status()
    assert policy["raw_audio_persisted"] is False
    assert policy["expired_purged_sessions"] == 1
    assert policy["total_purged_sessions"] == 1


def test_rest_and_websocket_phase8_lifecycle_delete_clear_and_no_audio_retained() -> None:
    settings = _phase8_settings(ttl_sec=300.0)
    token_a = _mint_user_jwt(settings, user_id="cust_alpha")
    token_b = _mint_user_jwt(settings, user_id="cust_beta")

    turns = [
        [
            StreamingTranscriptEvent(
                event_type="transcript.final",
                text="Show me Kashmiri Kani shawl",
                detected_language="en-IN",
                is_final=True,
            )
        ],
        [
            StreamingTranscriptEvent(
                event_type="transcript.final",
                text="What did I just ask?",
                detected_language="en-IN",
                is_final=True,
            )
        ],
    ]
    speech = FakeSpeechProvider(streaming_turns=turns)
    llm = FakeLLM(reply_text="Kanihama Kani shawl is ₹85,000.")
    runtime = VoiceGatewayRuntime(settings=settings, speech_provider=speech, llm_provider=llm)
    app = create_voice_app(runtime=runtime, settings=settings)
    pcm = _sine_pcm16(amplitude=4000, samples=1280)

    with TestClient(app) as client:
        # 1. User A opens session, completes turn, verifies zero raw audio kept in memory
        with client.websocket_connect("/api/v1/voice/ws") as ws_a:
            ws_a.send_json({"type": "session.start", "preferred_language": "en-IN", "auth_token": token_a})
            ready_a = ws_a.receive_json()
            assert ready_a["type"] == "session.ready"
            assert ready_a["capabilities"]["raw_audio_persisted"] is False
            sid_a = ready_a["session_id"]

            ws_a.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws_a.send_json({"type": "audio.end"})
            while True:
                evt = ws_a.receive_json()
                if evt["type"] == "assistant.audio.complete":
                    break

            stored_a = runtime.session_store.get_session(sid_a, touch=False)
            assert stored_a is not None
            assert len(stored_a.messages) == 2
            assert not contains_raw_audio(stored_a.messages)

            # 2. Attacker User B tries to hijack User A's active session via resume_session_id
            with client.websocket_connect("/api/v1/voice/ws") as ws_b:
                ws_b.send_json(
                    {
                        "type": "session.start",
                        "preferred_language": "en-IN",
                        "auth_token": token_b,
                        "resume_session_id": sid_a,
                    }
                )
                err_b = ws_b.receive_json()
                assert err_b["type"] == "assistant.error"
                assert err_b["code"] == "session_access_denied"

            # 3. Unauthenticated & cross-user REST DELETE attempts must be blocked (401 / 403)
            unauth_del = client.delete(f"/api/v1/voice/sessions/{sid_a}")
            assert unauth_del.status_code == 401

            cross_del = client.delete(
                f"/api/v1/voice/sessions/{sid_a}",
                headers={"Authorization": f"Bearer {token_b}"},
            )
            assert cross_del.status_code == 403

            # 4. User A triggers WS `session.clear` -> purges old ID and rotates to clean session
            ws_a.send_json({"type": "session.clear", "reason": "user_clear"})
            rotated = ws_a.receive_json()
            assert rotated["type"] == "session.ready"
            sid_a_new = rotated["session_id"]
            assert sid_a_new != sid_a
            assert runtime.session_store.get_session(sid_a, touch=False) is None
            assert runtime.session_store.get_session(sid_a_new, touch=False).messages == []

            # Do turn 2 on rotated session, then delete via authenticated REST DELETE
            ws_a.send_bytes(encode_hlva_frame(pcm, seq=1, sample_rate=16000))
            ws_a.send_json({"type": "audio.end"})
            while True:
                evt = ws_a.receive_json()
                if evt["type"] == "assistant.audio.complete":
                    break

        # 5. User A deletes rotated session via REST DELETE
        owner_del = client.delete(
            f"/api/v1/voice/sessions/{sid_a_new}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert owner_del.status_code == 200
        del_json = owner_del.json()
        assert del_json["deleted"] is True
        assert del_json["raw_audio_stored"] is False
        assert del_json["purged_turns"] == 1
        assert runtime.session_store.active_count == 0

        # Deleting again returns 404
        second_del = client.delete(
            f"/api/v1/voice/sessions/{sid_a_new}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert second_del.status_code == 404

        privacy_res = client.get("/api/v1/voice/privacy")
        assert privacy_res.status_code == 200
        privacy_data = privacy_res.json()
        assert privacy_data["raw_audio_persisted"] is False
        assert privacy_data["explicit_deleted_sessions"] >= 2
