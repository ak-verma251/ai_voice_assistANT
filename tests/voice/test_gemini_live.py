"""Live Gemini API integration smoke tests for Phase 4 Conversation Brain.

Skipped automatically unless `GEMINI_API_KEY` is configured in `.env`.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from backend.app.voice.brain import (
    ConversationManager,
    GeminiProvider,
    ToolCall,
    ToolDefinition,
    ToolResultMessage,
)
from backend.app.voice.config import get_voice_settings

_HAS_GEMINI_KEY = bool(get_voice_settings().get_gemini_api_key())
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not _HAS_GEMINI_KEY, reason="GEMINI_API_KEY not configured in .env"),
]


@pytest.mark.asyncio
async def test_live_gemini_hindi_conversation_and_tool_calling() -> None:
    gemini = GeminiProvider()
    mgr = ConversationManager(llm_provider=gemini)

    tools = [
        ToolDefinition(
            name="search_products",
            description="Search verified GI-certified Kashmiri crafts in the HunarLink catalog.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Craft or keyword to search"},
                },
                "required": ["query"],
            },
        )
    ]

    async def mock_catalog_tool(call: ToolCall, _ctx: Dict[str, Any]) -> ToolResultMessage:
        return ToolResultMessage(
            call_id=call.call_id,
            name=call.name,
            result={
                "products": [
                    {
                        "id": "hl-pash-002",
                        "title": "Heritage Ring Pashmina Shawl",
                        "category": "Pashmina & Cashmere",
                        "price_inr": 36000,
                        "gi_tag": "GI-JK-PASH-8821",
                        "artisan": "Bashir Ahmad Mir",
                        "location": "Srinagar, J&K",
                    }
                ]
            },
        )

    try:
        res1 = await mgr.process_turn(
            session_id="live_hi_1",
            user_text="मुझे कश्मीरी पश्मीना शॉल की कीमत और GI टैग बताओ।",
            stt_detected_language="hi-IN",
            user_role="CUSTOMER",
            tools=tools,
            tool_executor=mock_catalog_tool,
        )
        assert res1.used_fallback is False
        assert len(res1.tool_calls_executed) >= 1
        assert res1.tool_calls_executed[0].name == "search_products"
        assert "GI-JK-PASH-8821" in res1.display_text
        assert "36,000" in res1.display_text or "36000" in res1.display_text

        # Follow-up turn without repeating the product name
        res2 = await mgr.process_turn(
            session_id="live_hi_1",
            user_text="इसे किस कारीगर ने बनाया है?",
            stt_detected_language="hi-IN",
            user_role="CUSTOMER",
            tools=tools,
            tool_executor=mock_catalog_tool,
        )
        assert res2.used_fallback is False
        assert "Bashir" in res2.display_text or "बशीर" in res2.display_text
    finally:
        await gemini.aclose()
