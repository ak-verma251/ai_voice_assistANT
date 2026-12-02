"""Unit tests for Phase 3 Multilingual Language Engine (`language_manager.py`)."""

from __future__ import annotations

import pytest

from backend.app.voice.providers.base import STTMode
from backend.app.voice.providers.sarvam import SarvamSpeechProvider
from backend.app.voice.services import (
    LanguageManager,
    SessionLanguageState,
    TTSStrategy,
)


def test_registry_covers_priority_and_scheduled_indian_languages() -> None:
    mgr = LanguageManager()
    caps = mgr.list_capabilities()
    priority = mgr.list_capabilities(priority_only=True)

    assert len(caps) == 23
    assert [c.language_code for c in priority] == [
        "ks-IN",
        "ur-IN",
        "doi-IN",
        "pa-IN",
        "hi-IN",
        "en-IN",
    ]

    # Verify separate capability fields and honest TTS support boundaries
    for code in ("hi-IN", "pa-IN", "en-IN"):
        cap = mgr.get_capability(code)
        assert cap is not None
        assert cap.stt_supported is True
        assert cap.llm_supported is True
        assert cap.sarvam_tts_supported is True
        assert cap.default_sarvam_speaker is not None

    for code in ("doi-IN", "ks-IN", "ur-IN"):
        cap = mgr.get_capability(code)
        assert cap is not None
        assert cap.stt_supported is True
        assert cap.translation_supported is True
        assert cap.llm_supported is True
        assert cap.sarvam_tts_supported is False
        assert cap.default_sarvam_speaker is None
        assert cap.native_tts_fallback_available is True
        # Ensure unrelated Hindi/English tags never sneak into Dogri/Kashmiri/Urdu voice candidates
        assert all(not tag.startswith(("hi", "en")) for tag in cap.native_voice_candidates)


def test_registry_can_sync_from_speech_provider_interface() -> None:
    provider = SarvamSpeechProvider()
    mgr = LanguageManager(provider_capabilities=provider.get_supported_languages())
    assert mgr.get_capability("ks-IN").sarvam_tts_supported is False  # type: ignore[union-attr]
    assert mgr.get_capability("pa-IN").sarvam_tts_supported is True  # type: ignore[union-attr]


def test_preserves_detected_spoken_language_and_avoids_unnecessary_translation() -> None:
    mgr = LanguageManager()
    for lang, sample in [
        ("doi-IN", "पश्मीना शॉल दा के मुल्ल ऐ"),
        ("ks-IN", "پشمینہ شالُک قیمت کیاہ چھُ"),
        ("ur-IN", "کشمیری پشمینہ شال کی قیمت کیا ہے"),
        ("pa-IN", "ਪਸ਼ਮੀਨਾ ਸ਼ਾਲ ਦੀ ਕੀਮਤ ਕੀ ਹੈ"),
        ("hi-IN", "पश्मीना शॉल की कीमत क्या है"),
    ]:
        state = SessionLanguageState(session_id=f"s_{lang}", preferred_language="auto")
        res = mgr.resolve_turn_language(
            state,
            sample,
            stt_detected_language=lang,
            stt_confidence=0.95,
        )
        assert res.input_language == lang
        assert res.response_language == lang
        assert res.stt_mode != STTMode.TRANSLATE
        assert res.preserve_original_language is True


def test_detects_code_mixed_speech_without_false_positive_on_gi_ids() -> None:
    mgr = LanguageManager()

    # Pure Hindi + GI ID only -> not code-mixed English prose
    pure_with_id = mgr.detect_spoken_language(
        "कृपया GI-JK-PASH-8821 का विवरण दिखाएं",
        stt_detected_language="hi-IN",
    )
    assert pure_with_id.detected_language == "hi-IN"
    assert pure_with_id.is_code_mixed is False

    # Pure English containing "me" / "order" must NOT falsely trigger code-mix
    pure_english = mgr.detect_spoken_language(
        "Tell me about my order and Kani shawls",
        stt_detected_language="en-IN",
    )
    assert pure_english.detected_language == "en-IN"
    assert pure_english.is_code_mixed is False

    # Devanagari + English conversational words -> code-mixed
    mixed_dev = mgr.detect_spoken_language(
        "मुझे Kashmiri walnut chest का wholesale price बताओ",
        stt_detected_language="hi-IN",
    )
    assert mixed_dev.detected_language == "hi-IN"
    assert mixed_dev.is_code_mixed is True
    assert "en-IN" in mixed_dev.secondary_languages

    # Romanized Hinglish -> code-mixed
    hinglish = mgr.detect_spoken_language(
        "Pashmina shawl ka price kitna hai?",
        stt_detected_language="en-IN",
    )
    assert hinglish.is_code_mixed is True
    assert "hi-IN" in hinglish.secondary_languages


def test_tts_routing_sarvam_vs_native_fallback_and_text_only() -> None:
    mgr = LanguageManager(native_fallback_enabled=True)

    hi_plan = mgr.resolve_tts_plan("hi-IN", is_code_mixed=True)
    assert hi_plan.strategy == TTSStrategy.SARVAM_TTS
    assert hi_plan.sarvam_tts_supported is True
    assert hi_plan.sarvam_speaker == "simran_enhi_customer"

    for unsupported in ("doi-IN", "ks-IN", "ur-IN"):
        plan = mgr.resolve_tts_plan(unsupported)
        assert plan.strategy == TTSStrategy.NATIVE_FALLBACK
        assert plan.sarvam_tts_supported is False
        assert plan.sarvam_model is None
        assert plan.allow_unrelated_voice is False
        assert len(plan.native_voice_candidates) >= 2

    # Configurable fallback disable -> TEXT_ONLY
    text_only_plan = mgr.resolve_tts_plan("ur-IN", native_fallback_enabled=False)
    assert text_only_plan.strategy == TTSStrategy.TEXT_ONLY
    assert text_only_plan.native_fallback_enabled is False


def test_mid_conversation_language_switching_and_craft_noun_guard() -> None:
    mgr = LanguageManager()
    state = SessionLanguageState(session_id="conv_1", preferred_language="auto")

    # Craft query mentioning "Kashmiri" must NOT trigger a language switch
    r1 = mgr.resolve_turn_language(
        state,
        "Talk about Kashmiri crafts and walnut chests",
        stt_detected_language="en-IN",
    )
    assert r1.language_switched is False
    assert r1.response_language == "en-IN"

    # Explicit switch request to Urdu
    r2 = mgr.resolve_turn_language(
        state,
        "Please reply in Urdu from now on",
        stt_detected_language="en-IN",
    )
    assert r2.language_switched is True
    assert state.preferred_language == "ur-IN"
    assert r2.response_language == "ur-IN"
    assert r2.tts_plan.strategy == TTSStrategy.NATIVE_FALLBACK

    # Subsequent turn preserves Urdu preference even if STT detects English words
    r3 = mgr.resolve_turn_language(
        state,
        "Order HL-ORD-2026-7814 status",
        stt_detected_language="en-IN",
    )
    assert r3.language_switched is False
    assert r3.response_language == "ur-IN"

    # Explicit switch to Punjabi in Hindi/Romanized phrasing
    r4 = mgr.resolve_turn_language(
        state,
        "Punjabi mein baat karo",
        stt_detected_language="hi-IN",
    )
    assert r4.language_switched is True
    assert r4.response_language == "pa-IN"
    assert r4.tts_plan.strategy == TTSStrategy.SARVAM_TTS
    assert r4.tts_plan.sarvam_speaker == "anand_pa_conversation"


def test_entity_and_numeric_preservation_guards() -> None:
    mgr = LanguageManager()
    source = (
        "Order HL-ORD-2026-7814 for Hand-Carved Kashmiri Walnut Wood Dowry Chest "
        "by Ghulam Mohammad Wani in Anantnag (GI-JK-WNT-1180) costs ₹48,500 "
        "for 10 units on 20 Nov 2026."
    )
    valid_reply = (
        "आपका ऑर्डर HL-ORD-2026-7814 (Hand-Carved Kashmiri Walnut Wood Dowry Chest, "
        "कारीगर Ghulam Mohammad Wani, Anantnag, GI-JK-WNT-1180) ₹48,500 में "
        "10 units के लिए 20 Nov 2026 को बुक हुआ था।"
    )
    report_ok = mgr.verify_entity_preservation(
        source,
        valid_reply,
        extra_protected_names=["Hand-Carved Kashmiri Walnut Wood Dowry Chest", "Ghulam Mohammad Wani"],
    )
    assert report_ok.preserved is True
    assert report_ok.missing_tokens == []

    bad_reply = "आपका ऑर्डर तैयार है और कीमत पचास हज़ार है।"
    report_bad = mgr.verify_entity_preservation(
        source,
        bad_reply,
        extra_protected_names=["Ghulam Mohammad Wani"],
    )
    assert report_bad.preserved is False
    assert "HL-ORD-2026-7814" in report_bad.missing_tokens
    assert "₹48,500" in report_bad.missing_tokens
    assert "10 units" in report_bad.missing_tokens
    assert "20 Nov 2026" in report_bad.missing_tokens


def test_focus_languages_disambiguation_and_roman_hints() -> None:
    mgr = LanguageManager()

    # Perso-Arabic script disambiguation: Kashmiri vs Urdu
    ks_res = mgr.detect_spoken_language("پشمینہ شال کٲشُر چھُ؟")
    assert ks_res.detected_language == "ks-IN"

    ur_res = mgr.detect_spoken_language("اس پشمینہ شال کی قیمت کیا ہے؟")
    assert ur_res.detected_language == "ur-IN"

    # Devanagari lexical disambiguation: Dogri vs Hindi
    doi_res = mgr.detect_spoken_language("मिगी एह् पश्मीना शाल किन्ने दी मिलग?")
    assert doi_res.detected_language == "doi-IN"

    # Auto-mode STT misclassification guard: hi-IN/ur-IN upgraded on unmistakable Dogri/Kashmiri markers
    doi_from_hi = mgr.detect_spoken_language(
        "तुस किन्ने दे पैहे पुच्छदे ओ? एह् पश्मीना शाल किन्ने दी ऐ?",
        stt_detected_language="hi-IN",
        stt_confidence=0.72,
    )
    assert doi_from_hi.detected_language == "doi-IN"
    assert doi_from_hi.source == "stt+script"

    hi_stays_hi = mgr.detect_spoken_language(
        "पश्मीना शॉल की कीमत क्या है?",
        stt_detected_language="hi-IN",
        stt_confidence=0.91,
    )
    assert hi_stays_hi.detected_language == "hi-IN"

    ks_from_ur = mgr.detect_spoken_language(
        "پشمینہ شال کٲشُر چھُ؟",
        stt_detected_language="ur-IN",
        stt_confidence=0.69,
    )
    assert ks_from_ur.detected_language == "ks-IN"
    assert ks_from_ur.source == "stt+script"

    ur_stays_ur = mgr.detect_spoken_language(
        "اس پشمینہ شال کی قیمت کیا ہے؟",
        stt_detected_language="ur-IN",
        stt_confidence=0.92,
    )
    assert ur_stays_ur.detected_language == "ur-IN"

    # Gurmukhi Punjabi
    pa_res = mgr.detect_spoken_language("ਇਸ ਪਸ਼ਮੀਨਾ ਸ਼ਾਲ ਦੀ ਕੀਮਤ ਕਿੰਨੀ ਹੈ?")
    assert pa_res.detected_language == "pa-IN"

    # Romanized focus-language detection & Latin code-mix attribution
    assert mgr.detect_spoken_language("kyaah koshur pashmina shawl price chhu").detected_language == "ks-IN"
    assert mgr.detect_spoken_language("migi dogri shawl mull dasso").detected_language == "doi-IN"
    assert mgr.detect_spoken_language("tussi punjabi craft kinna dikhao").detected_language == "pa-IN"
    assert mgr.detect_spoken_language("adaab shukriya iski keemat bataye").detected_language == "ur-IN"

    en_ks_mix = mgr.detect_spoken_language(
        "Please check koshur shawl stock",
        stt_detected_language="en-IN",
    )
    assert en_ks_mix.detected_language == "en-IN"
    assert en_ks_mix.is_code_mixed is True
    assert "ks-IN" in en_ks_mix.secondary_languages


def test_regional_language_switch_and_focus_prompt_directives() -> None:
    mgr = LanguageManager()
    state = SessionLanguageState(session_id="focus_sess", preferred_language="auto")

    for phrase, expected in [
        ("کٲشُر منٛز بولیو", "ks-IN"),
        ("اردو میں بات کرو", "ur-IN"),
        ("डोगरी विच दस्सो", "doi-IN"),
        ("ਪੰਜਾਬੀ ਵਿੱਚ ਦੱਸੋ", "pa-IN"),
    ]:
        turn_res = mgr.resolve_turn_language(state, phrase)
        assert turn_res.language_switched is True
        assert turn_res.response_language == expected

    # Short direct switch commands (postposition without verb)
    for phrase, expected in [
        ("کٲشُر منٛز", "ks-IN"),
        ("اردو میں", "ur-IN"),
        ("डोगरी विच", "doi-IN"),
        ("ਪੰਜਾਬੀ ਵਿੱਚ", "pa-IN"),
    ]:
        intent = mgr.detect_language_switch_request(phrase)
        assert intent.requested is True
        assert intent.target_language == expected

    # Script & register prompt guidance for the 4 primary focus languages
    ks_dir = mgr.build_language_prompt_directive(
        response_language="ks-IN", input_language="ks-IN", is_code_mixed=False
    )
    ur_dir = mgr.build_language_prompt_directive(
        response_language="ur-IN", input_language="ur-IN", is_code_mixed=False
    )
    doi_dir = mgr.build_language_prompt_directive(
        response_language="doi-IN", input_language="doi-IN", is_code_mixed=False
    )
    pa_dir = mgr.build_language_prompt_directive(
        response_language="pa-IN", input_language="pa-IN", is_code_mixed=False
    )
    assert "Perso-Arabic" in ks_dir
    assert "Perso-Arabic" in ur_dir and "never Devanagari Hindi" in ur_dir
    assert "Devanagari" in doi_dir
    assert "जम्मू ते कश्मीर" in doi_dir
    assert "Jammu and Kashmir" in ks_dir
    assert "Gurmukhi" in pa_dir
