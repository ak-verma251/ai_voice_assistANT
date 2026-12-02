"""Live Gemini + HunarLink Tool Registry end-to-end integration tests.

Verifies real Google Gemini `gemini-4-hydrogen` tool-declaration acceptance across
all 21 registered tools and real RBAC-governed execution in multi-turn conversations.
Skipped automatically unless GEMINI_API_KEY is configured in `.env`.
"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient
import pytest

from backend.app.main import create_voice_app
from backend.app.voice.audio import AudioChunkManager, encode_hlva_frame, wav_bytes_to_pcm16
from backend.app.voice.brain import ConversationManager, GeminiProvider
from backend.app.voice.config import get_voice_settings
from backend.app.voice.tools import HunarLinkServiceAdapter, PermissionManager, create_default_tool_registry

_SETTINGS = get_voice_settings()
_HAS_GEMINI_KEY = bool(_SETTINGS.get_gemini_api_key())
_HAS_SARVAM_AND_GEMINI = bool(_SETTINGS.get_gemini_api_key() and _SETTINGS.get_sarvam_api_key())

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not _HAS_GEMINI_KEY, reason="GEMINI_API_KEY required in .env"),
]


@pytest.mark.asyncio
async def test_live_gemini_executes_real_hunarlink_tools_with_rbac() -> None:
    gemini = GeminiProvider(settings=_SETTINGS)
    pm = PermissionManager(settings=_SETTINGS)
    registry = create_default_tool_registry(permission_manager=pm, settings=_SETTINGS)
    brain = ConversationManager(llm_provider=gemini, settings=_SETTINGS)
    tool_defs = registry.get_tool_definitions()

    try:
        # Turn 1: Customer asks for Walnut Woodcraft prices -> Gemini must invoke tool & cite ₹48,500 / ₹14,800
        cust_jwt = pm.issue_jwt(user_id="user_1", roles=["CUSTOMER"], display_name="Priya Sharma")
        res1 = await brain.process_turn(
            session_id="live_tools_s1",
            user_text="Show me hand-carved Kashmiri walnut wood chests available on HunarLink and their prices.",
            stt_detected_language="en-IN",
            user_role="CUSTOMER",
            user_name="Priya Sharma",
            session_auth_context={"session_id": "live_tools_s1", "auth_token": cust_jwt},
            tools=tool_defs,
            tool_executor=registry.execute_tool,
        )
        assert not res1.used_fallback
        assert any(c.name in ("search_products", "find_products_by_category", "get_product_details") for c in res1.tool_calls_executed)
        assert "48,500" in res1.display_text or "14,800" in res1.display_text

        # Turn 2: Authenticated customer checks order HL-ORD-2026-7814 -> allowed via ownership check
        res2 = await brain.process_turn(
            session_id="live_tools_s1",
            user_text="What is the current status of my order HL-ORD-2026-7814?",
            stt_detected_language="en-IN",
            user_role="CUSTOMER",
            user_name="Priya Sharma",
            session_auth_context={"session_id": "live_tools_s1", "auth_token": cust_jwt},
            tools=tool_defs,
            tool_executor=registry.execute_tool,
        )
        assert not res2.used_fallback
        assert any(c.name in ("check_order_status", "track_shipment") for c in res2.tool_calls_executed)
        assert "packed" in res2.display_text.lower() or "hl-ord-2026-7814" in res2.display_text.lower()

        # Turn 3: Guest user tries checking HL-ORD-2026-7814 -> backend RBAC must deny cleanly!
        res_guest = await brain.process_turn(
            session_id="live_tools_guest",
            user_text="Check the status of order HL-ORD-2026-7814.",
            stt_detected_language="en-IN",
            user_role="GUEST",
            session_auth_context={"session_id": "live_tools_guest", "authenticated": False, "user_role": "GUEST"},
            tools=tool_defs,
            tool_executor=registry.execute_tool,
        )
        assert not res_guest.used_fallback
        assert any(r.is_error and r.result.get("code") == "authentication_required" for r in res_guest.tool_results)
    finally:
        await gemini.aclose()


@pytest.mark.asyncio
async def test_live_gemini_seller_tools_and_two_step_wholesale_confirmation() -> None:
    gemini = GeminiProvider(settings=_SETTINGS)
    pm = PermissionManager(settings=_SETTINGS)
    service = HunarLinkServiceAdapter(settings=_SETTINGS)
    registry = create_default_tool_registry(service_adapter=service, permission_manager=pm, settings=_SETTINGS)
    brain = ConversationManager(llm_provider=gemini, settings=_SETTINGS)
    tool_defs = registry.get_tool_definitions()

    try:
        # 1. Seller asks Gemini for their store sales & GI verification status -> strictly seller_1
        seller_jwt = pm.issue_jwt(
            user_id="seller_user_1",
            roles=["SELLER"],
            seller_id="seller_1",
            display_name="Ghulam Mohammad Wani",
        )
        res_seller = await brain.process_turn(
            session_id="live_seller_s1",
            user_text="What are my all-time total sales and my current GI verification badge?",
            stt_detected_language="en-IN",
            user_role="SELLER",
            user_name="Ghulam Mohammad Wani",
            session_auth_context={"session_id": "live_seller_s1", "auth_token": seller_jwt},
            tools=tool_defs,
            tool_executor=registry.execute_tool,
        )
        assert not res_seller.used_fallback
        assert any(c.name.startswith("get_seller_") for c in res_seller.tool_calls_executed)
        assert "1,45,500" in res_seller.display_text or "145500" in res_seller.display_text or "145,500" in res_seller.display_text

        # 2. Customer 2-turn wholesale RFQ confirmation with real Gemini
        cust_jwt = pm.issue_jwt(user_id="user_1", roles=["CUSTOMER"], display_name="Priya Sharma")
        rfq_s1 = await brain.process_turn(
            session_id="live_rfq_s1",
            user_text=(
                "Submit a wholesale enquiry for 20 units of listing ws-01 "
                "for organization Taj Luxury Hotels, contact Priya Sharma, delivery location Mumbai."
            ),
            stt_detected_language="en-IN",
            user_role="CUSTOMER",
            user_name="Priya Sharma",
            session_auth_context={"session_id": "live_rfq_s1", "auth_token": cust_jwt},
            tools=tool_defs,
            tool_executor=registry.execute_tool,
        )
        assert not rfq_s1.used_fallback
        assert rfq_s1.requires_confirmation is True
        assert len(service.get_wholesale_enquiries_for_user("user_1")) == 0

        rfq_s2 = await brain.process_turn(
            session_id="live_rfq_s1",
            user_text="Yes, please confirm and submit the wholesale enquiry now.",
            stt_detected_language="en-IN",
            user_role="CUSTOMER",
            user_name="Priya Sharma",
            session_auth_context={"session_id": "live_rfq_s1", "auth_token": cust_jwt},
            tools=tool_defs,
            tool_executor=registry.execute_tool,
        )
        assert not rfq_s2.used_fallback
        enquiries = service.get_wholesale_enquiries_for_user("user_1")
        assert len(enquiries) == 1
        assert enquiries[0]["rfq_id"] in rfq_s2.display_text or "Taj Luxury Hotels" in rfq_s2.display_text
    finally:
        await gemini.aclose()


@pytest.mark.skipif(not _HAS_SARVAM_AND_GEMINI, reason="Both SARVAM_API_KEY and GEMINI_API_KEY required in .env")
def test_live_end_to_end_speech_to_tool_to_speech_websocket() -> None:
    app = create_voice_app(settings=_SETTINGS)
    with TestClient(app) as client:
        runtime = app.state.voice_runtime
        cust_jwt = runtime.permission_manager.issue_jwt(
            user_id="user_1",
            roles=["CUSTOMER"],
            display_name="Priya Sharma",
        )

        # Synthesize crisp spoken customer order query in English (en-IN)
        tts_res = client.post(
            "/api/v1/voice/tts/stream",
            json={
                "text": "Please check the status of my order HL-ORD-2026-7814.",
                "language_code": "en-IN",
                "speaker": "simran_en_customer",
                "output_audio_codec": "wav",
                "speech_sample_rate": 16000,
            },
        )
        assert tts_res.status_code == 200
        pcm_bytes, sample_rate, _ch = wav_bytes_to_pcm16(tts_res.content)
        assert sample_rate == 16000

        with client.websocket_connect("/api/v1/voice/ws") as ws:
            ws.send_json(
                {
                    "type": "session.start",
                    "preferred_language": "en-IN",
                    "sample_rate": 16000,
                    "binary_framing": "hlva_v1",
                    "tts_codec": "mp3",
                    "auth_token": cust_jwt,
                }
            )
            ready = ws.receive_json()
            assert ready["type"] == "session.ready"
            assert ready["user_role"] == "CUSTOMER"
            assert ready["capabilities"]["authenticated"] is True
            assert ready["capabilities"]["tools_enabled"] is True

            padded = pcm_bytes + (b"\x00\x00" * int(16000 * 1.2))
            for seq, chunk in enumerate(AudioChunkManager.slice_chunks(padded, 5120)):
                ws.send_bytes(encode_hlva_frame(chunk, seq=seq, sample_rate=16000))
                time.sleep(0.01)
            ws.send_json({"type": "audio.end"})

            events = []
            while True:
                evt = ws.receive_json()
                events.append(evt)
                if evt["type"] == "assistant.error":
                    pytest.fail(f"Unexpected WebSocket assistant.error: {evt}")
                if evt["type"] == "assistant.audio.complete":
                    break

            event_types = [e["type"] for e in events]
            assert "transcript.final" in event_types
            assert "assistant.thinking" in event_types
            assert any(
                e["type"] == "assistant.thinking"
                and e.get("stage") == "tool_call"
                and e.get("tool_name") in ("check_order_status", "track_shipment")
                for e in events
            )
            final_text = next(e["full_text"] for e in events if e["type"] == "assistant.text" and e["is_final"])
            assert "Packed" in final_text or "Walnut" in final_text or "7814" in final_text
            assert any(e["type"] == "assistant.audio.chunk" for e in events)

