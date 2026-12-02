"""Comprehensive offline unit & integration tests for Phase 6 HunarLink Tool Integration."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from backend.app.main import create_voice_app
from backend.app.voice.audio import encode_hlva_frame
from backend.app.voice.brain import (
    ConversationManager,
    LLMGenerationConfig,
    LLMProviderInterface,
    LLMStreamChunk,
    ToolCall,
    ToolDefinition,
)
from backend.app.voice.config import VoiceSettings
from backend.app.voice.providers.base import (
    AudioStreamConfig,
    SpeechProviderInterface,
    StreamingSTTSession,
    StreamingTranscriptEvent,
    SynthesisResult,
    TranscriptResult,
    TTSAudioFormat,
)
from backend.app.voice.providers.sarvam.language_config import build_sarvam_capabilities
from backend.app.voice.runtime import VoiceGatewayRuntime
from backend.app.voice.tools import (
    HunarLinkServiceAdapter,
    PermissionManager,
    create_access_jwt,
    create_default_tool_registry,
)


def _settings(env: str = "development", jwt_secret: str = "test-secret-key-at-least-32-chars-long") -> VoiceSettings:
    return VoiceSettings(
        environment=env,  # type: ignore[arg-type]
        sarvam_api_key=SecretStr("test-sarvam-key"),
        gemini_api_key=SecretStr("test-gemini-key"),
        jwt_secret_key=SecretStr(jwt_secret),
    )


def _make_customer_ctx(pm: PermissionManager, *, user_id: str = "user_1", turn_seq: int = 1, user_text: str = "") -> Dict[str, Any]:
    token = pm.issue_jwt(user_id=user_id, roles=["CUSTOMER"], display_name="Priya Sharma")
    return {
        "session_id": f"sess_{user_id}",
        "auth_token": token,
        "turn_seq": turn_seq,
        "user_text": user_text,
    }


def _make_seller_ctx(pm: PermissionManager, *, user_id: str = "seller_user_1", seller_id: str = "seller_1") -> Dict[str, Any]:
    token = pm.issue_jwt(
        user_id=user_id,
        roles=["SELLER"],
        seller_id=seller_id,
        display_name="Ghulam Mohammad Wani",
    )
    return {
        "session_id": f"sess_{seller_id}",
        "auth_token": token,
        "turn_seq": 1,
        "user_text": "check my store stats",
    }


# ---------------------------------------------------------------------------
# Tool Catalog & Product Discovery Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registry_registers_all_21_tools_and_validates_product_discovery() -> None:
    s = _settings()
    registry = create_default_tool_registry(settings=s)
    names = set(registry.list_tool_names())
    assert len(names) == 21
    assert {
        "search_products",
        "find_products_by_category",
        "find_products_by_price_range",
        "get_product_details",
        "compare_products",
        "find_artisan_products_by_region",
        "check_order_status",
        "track_shipment",
        "get_seller_profile",
        "get_seller_listings",
        "get_seller_sales_stats",
        "get_seller_order_stats",
        "get_seller_inventory",
        "explain_listing_procedures",
        "get_seller_verification_status",
        "search_wholesale_products",
        "get_bulk_product_info",
        "collect_wholesale_requirements",
        "create_wholesale_enquiry",
        "explain_policies",
        "get_user_profile",
    } == names

    guest_ctx = {"session_id": "guest_s1", "turn_seq": 1, "user_text": "search pashmina"}

    # 1. Search products
    search_res = await registry.execute_tool(
        ToolCall(call_id="c1", name="search_products", arguments={"query": "Pashmina"}),
        guest_ctx,
    )
    assert not search_res.is_error
    assert search_res.result["count"] >= 2
    titles = [p["title"] for p in search_res.result["products"]]
    assert any("Pashmina" in t for t in titles)

    # 2. Category filter + ascending price sort
    cat_res = await registry.execute_tool(
        ToolCall(
            call_id="c2",
            name="find_products_by_category",
            arguments={"category": "Walnut Woodcraft", "sort_by": "price_asc"},
        ),
        guest_ctx,
    )
    assert not cat_res.is_error
    prices = [p["price_inr"] for p in cat_res.result["products"]]
    assert prices == sorted(prices)

    # 3. Price range + invalid bounds check
    range_res = await registry.execute_tool(
        ToolCall(
            call_id="c3",
            name="find_products_by_price_range",
            arguments={"min_price": 1000, "max_price": 20000},
        ),
        guest_ctx,
    )
    assert not range_res.is_error
    assert all(1000 <= p["price_inr"] <= 20000 for p in range_res.result["products"])

    bad_range = await registry.execute_tool(
        ToolCall(
            call_id="c3b",
            name="find_products_by_price_range",
            arguments={"min_price": 50000, "max_price": 1000},
        ),
        guest_ctx,
    )
    assert bad_range.is_error
    assert bad_range.result["code"] == "invalid_arguments"

    # 4. Product details + craft care + GI verification info
    detail_res = await registry.execute_tool(
        ToolCall(call_id="c4", name="get_product_details", arguments={"product_id": "hl-pash-002"}),
        guest_ctx,
    )
    assert not detail_res.is_error
    assert detail_res.result["found"] is True
    assert detail_res.result["product"]["gi_number"] == "GI-JK-PASH-8821"
    assert "care_instructions" in detail_res.result["product"]

    # 5. Compare products
    cmp_res = await registry.execute_tool(
        ToolCall(call_id="c5", name="compare_products", arguments={"product_ids": ["hl-waln-001", "hl-pash-002"]}),
        guest_ctx,
    )
    assert not cmp_res.is_error
    assert cmp_res.result["count"] == 2

    # 6. Artisan region discovery (cluster-specific & UT-wide Jammu and Kashmir)
    reg_res = await registry.execute_tool(
        ToolCall(call_id="c6", name="find_artisan_products_by_region", arguments={"region": "Kanihama"}),
        guest_ctx,
    )
    assert not reg_res.is_error
    assert reg_res.result["count"] >= 1
    assert reg_res.result["products"][0]["gi_number"] == "GI-JK-KANI-3024"

    jk_reg_res = await registry.execute_tool(
        ToolCall(call_id="c6b", name="find_artisan_products_by_region", arguments={"region": "Jammu and Kashmir"}),
        guest_ctx,
    )
    assert not jk_reg_res.is_error
    assert jk_reg_res.result["count"] >= 2

    # 7. Explain return & cancellation policies
    pol_res = await registry.execute_tool(
        ToolCall(call_id="c7", name="explain_policies", arguments={"topic": "returns"}),
        guest_ctx,
    )
    assert not pol_res.is_error
    assert "Authenticity Refund Guarantee" in pol_res.result["summary"]


# ---------------------------------------------------------------------------
# Order Ownership, Seller Isolation & Spoofing Defense Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_order_ownership_and_guest_denial() -> None:
    s = _settings()
    pm = PermissionManager(settings=s)
    registry = create_default_tool_registry(permission_manager=pm, settings=s)

    # Guest denied from checking orders or tracking shipments
    guest_ctx = {"session_id": "guest_o1", "turn_seq": 1}
    denied = await registry.execute_tool(
        ToolCall(call_id="o0", name="check_order_status", arguments={"order_id": "HL-ORD-2026-7814"}),
        guest_ctx,
    )
    assert denied.is_error
    assert denied.result["code"] == "authentication_required"

    # Authenticated user_1 succeeds on own order and shipment tracking
    cust_ctx = _make_customer_ctx(pm, user_id="user_1")
    own_order = await registry.execute_tool(
        ToolCall(call_id="o1", name="check_order_status", arguments={"order_id": "HL-ORD-2026-7814"}),
        cust_ctx,
    )
    assert not own_order.is_error
    assert own_order.result["found"] is True
    assert own_order.result["order"]["status"] == "Packed at Loom"

    track_res = await registry.execute_tool(
        ToolCall(call_id="o2", name="track_shipment", arguments={"order_id": "HL-ORD-2026-7814"}),
        cust_ctx,
    )
    assert not track_res.is_error
    assert track_res.result["has_tracking_data"] is True
    assert track_res.result["tracking"]["tracking_number"] == "BD-JK-883412"
    assert len(track_res.result["timeline"]) == 5

    # Cross-buyer isolation: user_1 MUST NOT see user_2's order HL-ORD-2026-9901
    cross_order = await registry.execute_tool(
        ToolCall(call_id="o3", name="check_order_status", arguments={"order_id": "HL-ORD-2026-9901"}),
        cust_ctx,
    )
    assert cross_order.is_error
    assert cross_order.result["code"] == "order_ownership_denied"

    audits = registry.get_audit_logs(session_id="sess_user_1")
    assert any(a.tool_name == "check_order_status" and a.decision == "denied" for a in audits)


@pytest.mark.asyncio
async def test_seller_tools_enforce_role_and_block_identity_spoofing() -> None:
    s = _settings()
    pm = PermissionManager(settings=s)
    registry = create_default_tool_registry(permission_manager=pm, settings=s)

    # Customer cannot invoke seller private tools
    cust_ctx = _make_customer_ctx(pm, user_id="user_1")
    denied_cust = await registry.execute_tool(
        ToolCall(call_id="s0", name="get_seller_sales_stats", arguments={}),
        cust_ctx,
    )
    assert denied_cust.is_error
    assert denied_cust.result["code"] == "insufficient_role"

    # Seller 1 gets exclusively Seller 1's stats, listings, orders, inventory, verification
    seller_ctx = _make_seller_ctx(pm, user_id="seller_user_1", seller_id="seller_1")
    prof = await registry.execute_tool(ToolCall(call_id="s1", name="get_seller_profile", arguments={}), seller_ctx)
    stats = await registry.execute_tool(ToolCall(call_id="s2", name="get_seller_sales_stats", arguments={}), seller_ctx)
    orders = await registry.execute_tool(ToolCall(call_id="s3", name="get_seller_order_stats", arguments={}), seller_ctx)
    listings = await registry.execute_tool(ToolCall(call_id="s4", name="get_seller_listings", arguments={}), seller_ctx)
    inv = await registry.execute_tool(ToolCall(call_id="s5", name="get_seller_inventory", arguments={"low_stock_only": True}), seller_ctx)
    verif = await registry.execute_tool(ToolCall(call_id="s6", name="get_seller_verification_status", arguments={}), seller_ctx)
    proc = await registry.execute_tool(ToolCall(call_id="s7", name="explain_listing_procedures", arguments={}), seller_ctx)

    assert not prof.is_error and prof.result["seller_id"] == "seller_1"
    assert not stats.is_error and stats.result["total_sales_inr"] == 145500
    assert not orders.is_error and orders.result["pending_dispatches"] == 1
    assert not listings.is_error and listings.result["count"] == 2
    assert not inv.is_error and inv.result["inventory"][0]["stock"] <= 3
    assert not verif.is_error and verif.result["gi_badge"] == "GI-JK-WNT-1180"
    assert not proc.is_error and len(proc.result["required_steps"]) == 4

    # Adversarial test: LLM tries passing seller_id="seller_2" or user_id="user_2" -> REJECTED!
    spoofed = await registry.execute_tool(
        ToolCall(call_id="s_spoof", name="get_seller_sales_stats", arguments={"seller_id": "seller_2"}),
        seller_ctx,
    )
    assert spoofed.is_error
    assert spoofed.result["code"] == "identity_override_forbidden"

    # Adversarial SQL injection & unknown arbitrary tool -> REJECTED!
    sql_attack = await registry.execute_tool(
        ToolCall(call_id="sql1", name="search_products", arguments={"query": "Pashmina'; DROP TABLE users; --"}),
        cust_ctx,
    )
    assert sql_attack.is_error
    assert sql_attack.result["code"] == "unsafe_input_rejected"

    unknown = await registry.execute_tool(
        ToolCall(call_id="unk1", name="execute_raw_sql", arguments={"sql": "SELECT * FROM users"}),
        seller_ctx,
    )
    assert unknown.is_error
    assert unknown.result["code"] == "unknown_tool"


# ---------------------------------------------------------------------------
# Wholesale Discovery, Draft Collection & Two-Step Confirmation Gate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_wholesale_rfq_enforces_moq_and_two_step_confirmation() -> None:
    s = _settings()
    pm = PermissionManager(settings=s)
    service = HunarLinkServiceAdapter(settings=s)
    registry = create_default_tool_registry(service_adapter=service, permission_manager=pm, settings=s)

    cust_ctx = _make_customer_ctx(pm, user_id="user_1", turn_seq=1, user_text="Create bulk enquiry for Pashmina stoles")

    # Discovery & partial requirement tracking
    ws_list = await registry.execute_tool(
        ToolCall(call_id="w1", name="search_wholesale_products", arguments={"category": "Pashmina"}),
        cust_ctx,
    )
    assert not ws_list.is_error and ws_list.result["count"] >= 1

    bulk = await registry.execute_tool(
        ToolCall(call_id="w2", name="get_bulk_product_info", arguments={"listing_id": "ws-01", "quantity": 25}),
        cust_ctx,
    )
    assert not bulk.is_error and bulk.result["bulk_info"]["estimated_unit_price_inr"] == 14800

    draft = await registry.execute_tool(
        ToolCall(call_id="w3", name="collect_wholesale_requirements", arguments={"listing_id": "ws-01", "quantity": 25}),
        cust_ctx,
    )
    assert not draft.is_error and not draft.result["ready_to_confirm"]
    assert "organization" in draft.result["missing_fields"]

    # Reject below-MOQ request up front
    low_qty = await registry.execute_tool(
        ToolCall(
            call_id="w_low",
            name="create_wholesale_enquiry",
            arguments={
                "listing_id": "ws-01",
                "quantity": 3,
                "organization": "Taj Hotels",
                "contact_name": "Priya Sharma",
                "delivery_location": "Mumbai",
                "confirm": True,
            },
        ),
        cust_ctx,
    )
    assert low_qty.is_error and low_qty.result["code"] == "moq_not_met"

    # Turn 1: Even if LLM passes confirm=True, same turn MUST require explicit user confirmation
    rfq_args = {
        "listing_id": "ws-01",
        "quantity": 25,
        "organization": "Taj Luxury Hotels",
        "contact_name": "Priya Sharma",
        "delivery_location": "Mumbai",
        "confirm": True,
    }
    step1 = await registry.execute_tool(
        ToolCall(call_id="w4", name="create_wholesale_enquiry", arguments=rfq_args),
        cust_ctx,
    )
    assert not step1.is_error
    assert step1.result["requires_confirmation"] is True
    assert len(service.get_wholesale_enquiries_for_user("user_1")) == 0

    # Turn 2 with negation word MUST still not submit
    neg_ctx = {**cust_ctx, "turn_seq": 2, "user_text": "No, wait do not submit yet"}
    step_neg = await registry.execute_tool(
        ToolCall(call_id="w5", name="create_wholesale_enquiry", arguments=rfq_args),
        neg_ctx,
    )
    assert step_neg.result.get("requires_confirmation") is True
    assert len(service.get_wholesale_enquiries_for_user("user_1")) == 0

    # Turn 3 with explicit user confirmation executes the RFQ cleanly
    yes_ctx = {**cust_ctx, "turn_seq": 3, "user_text": "Yes, confirm and submit the wholesale enquiry"}
    step2 = await registry.execute_tool(
        ToolCall(call_id="w6", name="create_wholesale_enquiry", arguments=rfq_args),
        yes_ctx,
    )
    assert not step2.is_error
    assert step2.result["success"] is True
    assert step2.result["enquiry"]["rfq_id"].startswith("HL-RFQ-")
    assert len(service.get_wholesale_enquiries_for_user("user_1")) == 1


# ---------------------------------------------------------------------------
# JWT Security, Tampering & Full WebSocket Gateway E2E Tests
# ---------------------------------------------------------------------------


def test_jwt_tampering_expiry_and_production_secret_requirements() -> None:
    s = _settings(env="development", jwt_secret="my-32-byte-dev-jwt-secret-value-123")
    pm = PermissionManager(settings=s)

    valid_jwt = pm.issue_jwt(user_id="user_1", roles=["CUSTOMER"])
    ident = pm.authenticate_token(valid_jwt)
    assert ident.authenticated and ident.user_id == "user_1" and ident.role == "CUSTOMER"

    # Expired token fails
    expired = create_access_jwt(
        {"sub": "user_1", "user_id": "user_1", "roles": ["CUSTOMER"], "exp": int(time.time()) - 10},
        secret="my-32-byte-dev-jwt-secret-value-123",
    )
    with pytest.raises(Exception, match="expired"):
        pm.authenticate_token(expired)

    # alg=none unsigned token fails
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "admin", "roles": ["ADMIN"], "exp": int(time.time()) + 300}).encode()).rstrip(b"=").decode()
    with pytest.raises(Exception, match="algorithm"):
        pm.authenticate_token(f"{header}.{payload}.")

    # Production without JWT_SECRET_KEY refuses signing
    prod_s = VoiceSettings(
        environment="production",
        sarvam_api_key=SecretStr("k"),
        gemini_api_key=SecretStr("g"),
        jwt_secret_key=None,
    )
    prod_pm = PermissionManager(settings=prod_s)
    assert prod_s.get_jwt_secret_key() == ""
    with pytest.raises(Exception, match="JWT_SECRET_KEY"):
        prod_pm.authenticate_token(valid_jwt)


class _FakeSpeech(SpeechProviderInterface):
    def __init__(self, spoken_text: str) -> None:
        self._spoken = spoken_text

    async def transcribe(self, audio_bytes: bytes, **_kwargs: Any) -> TranscriptResult:
        return TranscriptResult(text=self._spoken, detected_language="en-IN", language_confidence=0.98)

    def start_streaming_transcription(self, config: AudioStreamConfig) -> StreamingSTTSession:
        class _FailStream(StreamingSTTSession):
            async def __aenter__(self) -> "_FailStream":
                raise RuntimeError("Force clean REST fallback in test")

            async def __aexit__(self, *_a: Any) -> None:
                return None

            async def send_audio_chunk(self, _b: bytes) -> None:
                return None

            async def flush(self) -> None:
                return None

            async def end_turn(self) -> None:
                return None

            async def ping(self) -> None:
                return None

            async def update_config(self, **_k: Any) -> None:
                return None

            async def receive_events(self) -> AsyncIterator[StreamingTranscriptEvent]:
                if False:
                    yield  # pragma: no cover

            async def aclose(self) -> None:
                return None

        return _FailStream()

    async def synthesize(self, text: str, *, language_code: str, **_k: Any) -> SynthesisResult:
        return SynthesisResult(
            audio_bytes=b"WAV",
            content_type="audio/wav",
            audio_format=TTSAudioFormat.WAV,
            sample_rate=22050,
            language_code=language_code,
            speaker="simran_en_customer",
        )

    async def synthesize_stream(self, text: str, **_k: Any) -> AsyncIterator[bytes]:
        yield b"mp3-chunk-1"

    def get_supported_languages(self):
        return build_sarvam_capabilities()


class _ToolCallingLLM(LLMProviderInterface):
    def get_provider_name(self) -> str:
        return "fake-tool-llm"

    async def warmup(self) -> Dict[str, Any]:
        return {"provider": "fake-tool-llm", "ready": True}

    async def generate_stream(
        self,
        *,
        messages: Any,
        system_instruction: str,
        tools: Optional[List[ToolDefinition]] = None,
        config: Optional[LLMGenerationConfig] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        if messages and messages[-1].role == "tool":
            tool_res = messages[-1].tool_results[0]
            if tool_res.is_error:
                yield LLMStreamChunk(
                    event_type="text",
                    text_delta=f"Access notice: {tool_res.result.get('error')}",
                    model_used="fake-flash",
                )
            else:
                order = tool_res.result.get("order", {})
                yield LLMStreamChunk(
                    event_type="text",
                    text_delta=f"Your order {order.get('id')} is currently {order.get('status')}.",
                    model_used="fake-flash",
                )
            yield LLMStreamChunk(event_type="done", model_used="fake-flash")
            return

        yield LLMStreamChunk(
            event_type="tool_call",
            tool_calls=[
                ToolCall(
                    call_id="call_ord_1",
                    name="check_order_status",
                    arguments={"order_id": "HL-ORD-2026-7814"},
                )
            ],
            model_used="fake-flash",
        )
        yield LLMStreamChunk(event_type="done", model_used="fake-flash")

    async def aclose(self) -> None:
        return None


def test_websocket_tool_execution_respects_jwt_vs_guest_and_invalid_token() -> None:
    s = _settings()
    runtime = VoiceGatewayRuntime(
        settings=s,
        speech_provider=_FakeSpeech("Check my order HL-ORD-2026-7814"),
        llm_provider=_ToolCallingLLM(),
    )
    app = create_voice_app(runtime=runtime, settings=s)
    pcm = (b"\x20\x10" * 1280)  # 80ms mono 16kHz PCM frame (2560 bytes >= 50ms threshold)

    with TestClient(app) as client:
        # REST /tools lists all 21 tools; invalid Bearer fails with 401
        tools_ok = client.get("/api/v1/voice/tools")
        assert tools_ok.status_code == 200
        assert len(tools_ok.json()["tools"]) == 21

        bad_rest = client.get("/api/v1/voice/tools", headers={"Authorization": "Bearer invalid.jwt.here"})
        assert bad_rest.status_code == 401

        # 1. Invalid JWT on WebSocket session.start is rejected cleanly
        with client.websocket_connect("/api/v1/voice/ws") as ws_bad:
            ws_bad.send_json({"type": "session.start", "auth_token": "tampered.jwt.token"})
            err = ws_bad.receive_json()
            assert err["type"] == "assistant.error"
            assert err["code"] == "authentication_failed"

        # 2. Guest user cannot read HL-ORD-2026-7814 via voice pipeline
        with client.websocket_connect("/api/v1/voice/ws") as ws_guest:
            ws_guest.send_json({"type": "session.start", "preferred_language": "en-IN"})
            ready = ws_guest.receive_json()
            assert ready["user_role"] == "GUEST"
            ws_guest.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws_guest.send_json({"type": "audio.end"})
            guest_texts = []
            while True:
                evt = ws_guest.receive_json()
                if evt["type"] == "assistant.error":
                    pytest.fail(f"Unexpected guest WS error: {evt}")
                if evt["type"] == "assistant.text" and evt["is_final"]:
                    guest_texts.append(evt["full_text"])
                if evt["type"] == "assistant.audio.complete":
                    break
            assert "sign in" in guest_texts[0].lower()

        # 3. Authenticated CUSTOMER user_1 retrieves order HL-ORD-2026-7814 live over WebSocket
        cust_jwt = runtime.permission_manager.issue_jwt(user_id="user_1", roles=["CUSTOMER"], display_name="Priya Sharma")
        with client.websocket_connect("/api/v1/voice/ws") as ws_auth:
            ws_auth.send_json({"type": "session.start", "preferred_language": "en-IN", "auth_token": cust_jwt})
            ready = ws_auth.receive_json()
            assert ready["user_role"] == "CUSTOMER"
            assert ready["capabilities"]["authenticated"] is True
            ws_auth.send_bytes(encode_hlva_frame(pcm, seq=0, sample_rate=16000))
            ws_auth.send_json({"type": "audio.end"})

            events = []
            while True:
                evt = ws_auth.receive_json()
                events.append(evt)
                if evt["type"] == "assistant.error":
                    pytest.fail(f"Unexpected auth WS error: {evt}")
                if evt["type"] == "assistant.audio.complete":
                    break

            final_txt = next(e["full_text"] for e in events if e["type"] == "assistant.text" and e["is_final"])
            assert "HL-ORD-2026-7814" in final_txt
            assert "Packed at Loom" in final_txt


@pytest.mark.asyncio
async def test_remaining_tools_spoken_ids_seller_isolation_and_user_profile() -> None:
    s = _settings()
    pm = PermissionManager(settings=s)
    service = HunarLinkServiceAdapter(settings=s)
    registry = create_default_tool_registry(service_adapter=service, permission_manager=pm, settings=s)

    # 1. Customer order list mode & voice-normalized ID lookup ("hl ord 2026 7814")
    cust1_ctx = _make_customer_ctx(pm, user_id="user_1")
    order_list = await registry.execute_tool(
        ToolCall(call_id="ol1", name="check_order_status", arguments={}),
        cust1_ctx,
    )
    assert not order_list.is_error and order_list.result["count"] == 2
    assert {o["id"] for o in order_list.result["orders"]} == {"HL-ORD-2026-7814", "HL-ORD-2026-7402"}

    spoken_order = await registry.execute_tool(
        ToolCall(call_id="ol2", name="check_order_status", arguments={"order_id": "hl ord 2026 7814"}),
        cust1_ctx,
    )
    assert not spoken_order.is_error and spoken_order.result["order"]["id"] == "HL-ORD-2026-7814"

    spoken_gi = await registry.execute_tool(
        ToolCall(call_id="gi1", name="get_product_details", arguments={"product_id": "GI JK WNT 1180"}),
        cust1_ctx,
    )
    assert not spoken_gi.is_error and spoken_gi.result["found"] is True
    assert spoken_gi.result["product"]["id"] == "hl-waln-001"

    # 2. Pre-dispatch shipment tracking (tracking is None) on user_2's own order
    cust2_ctx = _make_customer_ctx(pm, user_id="user_2")
    no_track = await registry.execute_tool(
        ToolCall(call_id="tr2", name="track_shipment", arguments={"order_id": "HL-ORD-2026-9901"}),
        cust2_ctx,
    )
    assert not no_track.is_error
    assert no_track.result["has_tracking_data"] is False
    assert "Stage 3" in no_track.result["tracking_note"]

    # 3. User profile RBAC: Guest denied, Customer allowed (no secrets leaked)
    guest_prof = await registry.execute_tool(
        ToolCall(call_id="up0", name="get_user_profile", arguments={}),
        {"session_id": "g_prof", "turn_seq": 1},
    )
    assert guest_prof.is_error and guest_prof.result["code"] == "authentication_required"

    user1_prof = await registry.execute_tool(
        ToolCall(call_id="up1", name="get_user_profile", arguments={}),
        cust1_ctx,
    )
    assert not user1_prof.is_error and user1_prof.result["first_name"] == "Priya"
    assert "password" not in user1_prof.result

    # 4. Cross-seller isolation: seller_2 sees strictly seller_2 stats and never seller_1's
    seller2_ctx = _make_seller_ctx(pm, user_id="seller_user_2", seller_id="seller_2")
    s2_stats = await registry.execute_tool(
        ToolCall(call_id="s2_st", name="get_seller_sales_stats", arguments={"period": "last_30_days"}),
        seller2_ctx,
    )
    assert not s2_stats.is_error
    assert s2_stats.result["seller_id"] == "seller_2"
    assert s2_stats.result["total_sales_inr"] == 72000

    # 5. Wholesale retail-catalog tier calculation, full draft collection & admin-routed RFQ
    bulk_retail = await registry.execute_tool(
        ToolCall(call_id="wb1", name="get_bulk_product_info", arguments={"product_id": "hl-pash-002", "quantity": 50}),
        cust1_ctx,
    )
    assert not bulk_retail.is_error and bulk_retail.result["bulk_info"]["applied_discount_pct"] == 25

    full_draft = await registry.execute_tool(
        ToolCall(
            call_id="wd1",
            name="collect_wholesale_requirements",
            arguments={
                "listing_id": "ws-02",
                "quantity": 15,
                "organization": "Kashmir Trade House",
                "contact_name": "Priya Sharma",
                "delivery_location": "Jaipur",
            },
        ),
        cust1_ctx,
    )
    assert not full_draft.is_error and full_draft.result["ready_to_confirm"] is True

    rfq_local_seller_args = {
        "listing_id": "ws-02",
        "quantity": 15,
        "organization": "Kashmir Trade House",
        "contact_name": "Priya Sharma",
        "delivery_location": "Jaipur",
        "buyer_role_type": "local_seller",
    }
    await registry.execute_tool(
        ToolCall(call_id="w_adm_1", name="create_wholesale_enquiry", arguments=rfq_local_seller_args),
        {**cust1_ctx, "turn_seq": 1, "user_text": "Submit local seller RFQ"},
    )
    res_adm = await registry.execute_tool(
        ToolCall(call_id="w_adm_2", name="create_wholesale_enquiry", arguments=rfq_local_seller_args),
        {**cust1_ctx, "turn_seq": 2, "user_text": "Yes, please confirm"},
    )
    assert not res_adm.is_error
    assert res_adm.result["enquiry"]["routed_to"] == "HunarLink Admin Desk"

    # 6. Policy topics coverage
    for topic in ("cancellation", "escrow", "gi_verification", "shipping", "privacy", "all"):
        pol = await registry.execute_tool(
            ToolCall(call_id=f"pol_{topic}", name="explain_policies", arguments={"topic": topic}),
            cust1_ctx,
        )
        assert not pol.is_error

