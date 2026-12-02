"""Central Multilingual Language Engine for HunarLink Voice Assistant.

Covers the 6 priority languages (Hindi, Dogri, Kashmiri, Urdu, Punjabi, English)
plus all remaining Indian scheduled languages supported by Sarvam Saaras v4.

Enforces separate capability tracking across STT, Translation, LLM, Sarvam TTS,
and browser Web Speech API fallback so unsupported TTS languages (such as Dogri,
Kashmiri, and Urdu) never falsely claim Sarvam TTS support or silently play an
unrelated voice.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, Field

from ..providers.base import ProviderCapabilities, SpeechProviderInterface, STTMode
from ..providers.sarvam.language_config import (
    BULBUL_MODEL,
    BULBUL_V4_DEFAULT_SPEAKER_BY_LANG,
    BULBUL_V4_SPEAKERS_BY_LANG,
    BULBUL_V4_SUPPORTED_LANGUAGES,
    SAARAS_MODEL,
    SAARAS_V4_LANGUAGE_META,
    canonicalize_language_code,
)

PRIORITY_LANGUAGE_ORDER: Tuple[str, ...] = (
    "ks-IN",
    "ur-IN",
    "doi-IN",
    "pa-IN",
    "hi-IN",
    "en-IN",
)

# Compatible Unicode script families per canonical BCP-47 language code.
# Latin is allowed globally for code-mixed entities, GI tags, and brand names.
_SCRIPT_FAMILIES_BY_LANG: Dict[str, Tuple[str, ...]] = {
    "hi-IN": ("devanagari",),
    "doi-IN": ("devanagari",),
    "ks-IN": ("perso_arabic", "devanagari"),
    "ur-IN": ("perso_arabic",),
    "pa-IN": ("gurmukhi", "perso_arabic"),
    "en-IN": ("latin",),
    "bn-IN": ("bengali",),
    "as-IN": ("bengali",),
    "mni-IN": ("bengali", "meitei"),
    "gu-IN": ("gujarati",),
    "od-IN": ("odia",),
    "ta-IN": ("tamil",),
    "te-IN": ("telugu",),
    "kn-IN": ("kannada",),
    "ml-IN": ("malayalam",),
    "mr-IN": ("devanagari",),
    "ne-IN": ("devanagari",),
    "kok-IN": ("devanagari",),
    "sa-IN": ("devanagari",),
    "brx-IN": ("devanagari",),
    "mai-IN": ("devanagari",),
    "sd-IN": ("perso_arabic", "devanagari"),
    "sat-IN": ("ol_chiki",),
}

# Same-language BCP-47 candidates ONLY (never cross-substitute hi-IN for doi-IN/ks-IN/ur-IN).
_NATIVE_VOICE_CANDIDATES: Dict[str, Tuple[str, ...]] = {
    "hi-IN": ("hi-IN", "hi"),
    "doi-IN": ("doi-IN", "doi"),
    "ks-IN": ("ks-IN", "ks-Arab", "ks-Deva", "ks"),
    "ur-IN": ("ur-IN", "ur-PK", "ur"),
    "pa-IN": ("pa-IN", "pa-Guru-IN", "pa-PK", "pa"),
    "en-IN": ("en-IN", "en-GB", "en-US", "en"),
}

_LANGUAGE_SWITCH_NAME_ALIASES: Dict[str, str] = {
    "hindi": "hi-IN",
    "हिन्दी": "hi-IN",
    "हिंदी": "hi-IN",
    "kashmiri": "ks-IN",
    "koshur": "ks-IN",
    "kaeshur": "ks-IN",
    "कश्मीरी": "ks-IN",
    "कॉशुर": "ks-IN",
    "कोशुर": "ks-IN",
    "کٲشُر": "ks-IN",
    "کشمیری": "ks-IN",
    "کٔشیٖری": "ks-IN",
    "urdu": "ur-IN",
    "उर्दू": "ur-IN",
    "اردو": "ur-IN",
    "اُردو": "ur-IN",
    "dogri": "doi-IN",
    "डोगरी": "doi-IN",
    "डोगरा": "doi-IN",
    "ڈوگری": "doi-IN",
    "punjabi": "pa-IN",
    "panjabi": "pa-IN",
    "पंजाबी": "pa-IN",
    "ਪੰਜਾਬੀ": "pa-IN",
    "پنجابی": "pa-IN",
    "english": "en-IN",
    "अंग्रेजी": "en-IN",
    "अंग्रेज़ी": "en-IN",
    "bengali": "bn-IN",
    "bangla": "bn-IN",
    "tamil": "ta-IN",
    "telugu": "te-IN",
    "gujarati": "gu-IN",
    "kannada": "kn-IN",
    "malayalam": "ml-IN",
    "marathi": "mr-IN",
    "odia": "od-IN",
    "oriya": "od-IN",
    "assamese": "as-IN",
    "nepali": "ne-IN",
    "konkani": "kok-IN",
    "sindhi": "sd-IN",
    "sanskrit": "sa-IN",
    "santali": "sat-IN",
    "manipuri": "mni-IN",
    "bodo": "brx-IN",
    "maithili": "mai-IN",
}

# Patterns that detect explicit user requests to switch response language mid-conversation.
_SWITCH_VERB_RE = re.compile(
    r"\b(speak|talk|reply|respond|answer|switch|change|continue|bol(?:o|iye)?|baat\s+karo|jawab\s+do|likho)\b"
    r"|बोलो|बोलिए|बात\s*करो|जवाब\s*दो|समझाओ|गल्ल\s*करो|आक्खो|दस्सो|"
    r"گل|بولو|بولیو|ونِو|بات\s*کرو|جواب\s*دو|ਗੱਲ\s*ਕਰੋ|ਬੋਲੋ|ਦੱਸੋ",
    re.IGNORECASE,
)
_CRAFT_NOUN_AFTER_LANG_RE = re.compile(
    r"\b(?:crafts?|shawls?|stoles?|pashmina|walnut|wood(?:carving)?|rugs?|carpets?|art|embroider(?:y|ies)|artisans?|products?|items?)\b",
    re.IGNORECASE,
)

# Distinctive script & lexical cues for Kashmiri, Urdu, Dogri, Punjabi disambiguation.
_KASHMIRI_PERSO_CHARS_RE = re.compile(r"[\u0672\u0673\u0620\u06C4\u06C6\u06CE\u065B\u0655\u065F\u0657]")
_KASHMIRI_PERSO_LEXICAL_RE = re.compile(r"(?:چھُ|چھیٚ|ؤنکینس|تُہؠ|تۄہِ|سٟتؠ|کیٛاہ|کٲشُر|کٔریو|مہربانی\s+کٔرتھ)")
_DOGRI_DEVANAGARI_RE = re.compile(
    r"(?:^|\s)(?:तुस|तुसां|तुहाड़ा|तुगी|मिगी|किन्ने|केह्|केह्ड़ी|मुल्ल|आक्खो|दस्सो|दस्सेआ|हुण|ऐह्|एह्|अज्ज|खरा|माड़ा|ऐ|साढ़ा)(?=\s|[.,!?।॥]|$)"
)

_ROMAN_KASHMIRI_RE = re.compile(r"\b(?:kashur|koshur|kyaah|chhu|chhe|tuhund|wuchho|waniv|meharbani)\b", re.IGNORECASE)
_ROMAN_DOGRI_RE = re.compile(r"\b(?:migi|tugi|kinnay|mull|aakkho|dasso|tus|sadda|hun)\b", re.IGNORECASE)
_ROMAN_PUNJABI_RE = re.compile(r"\b(?:tussi|kiwen|tuhada|kinna|sanu|dassoo|paaji|satsriakal)\b", re.IGNORECASE)
_ROMAN_URDU_RE = re.compile(r"\b(?:adaab|shukriya|zaroor|meherbani|guzarish|keemat|bataiye|tashreef)\b", re.IGNORECASE)

# Common Romanized Hinglish / regional Latin tokens used to spot Latin code-mixing.
# Strictly excludes valid English words (such as "me" or "order").
_ROMAN_INDIC_HINTS_RE = re.compile(
    r"\b(kya|hai|hain|ka|ki|ke|ko|mein|mujhe|se|aur|bhi|nahi|nahin|haan|ji|"
    r"dikhao|batao|bataye|chahiye|kitna|kitne|keemat|daam|meri|mera|humara|"
    r"karo|kardo|karna|shukriya|namaste|adaab|tussi|kiwen|tuhada|kinna|"
    r"kithay|kyaa|kaise|kaisa|waala|wali|kashur|koshur|kyaah|chhu|migi|tugi|dasso)\b",
    re.IGNORECASE,
)

# Protected entity patterns: GI IDs, Order IDs, INR currency, quantities, dates, J&K craft clusters.
_GI_ID_RE = re.compile(r"\bGI(?:\s*#|\s*-\s*)[A-Z0-9-]{4,}\b", re.IGNORECASE)
_ORDER_ID_RE = re.compile(r"\bHL-ORD-[A-Z0-9-]+\b", re.IGNORECASE)
_PRICE_RE = re.compile(r"(?:₹|Rs\.?|INR)\s*\d[\d,]*(?:\.\d{1,2})?", re.IGNORECASE)
_QUANTITY_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:units?|pcs?|pieces?|kgs?|grams?|g|gm|microns?|µm|kpsi|moq)\b"
    r"|\bmoq\s*\d+\+?",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\b",
    re.IGNORECASE,
)
_KNOWN_LOCATIONS: Tuple[str, ...] = (
    "Srinagar",
    "Anantnag",
    "Budgam",
    "Kanihama",
    "Zadibal",
    "Baramulla",
    "Pulwama",
    "Kupwara",
    "Shopian",
    "Bandipora",
    "Ganderbal",
    "Ladakh",
    "Jammu",
    "Kashmir",
    "Basohli",
    "Basholi",
    "Samba",
    "Udhampur",
    "Kishtwar",
    "Doda",
    "Kathua",
    "Ramban",
    "Reasi",
    "Rajouri",
    "Poonch",
)


class TTSStrategy(str, Enum):
    """Speech synthesis execution strategy selected for a response turn."""

    SARVAM_TTS = "sarvam_tts"
    GATEWAY_FALLBACK = "gateway_fallback"
    NATIVE_FALLBACK = "native_speech_fallback"
    TEXT_ONLY = "text_only"


class LanguageCapability(BaseModel):
    """Granular per-language capability entry across STT, Translation, LLM, Sarvam TTS, and Native TTS."""

    language_code: str
    language_name: str
    native_name: str
    priority_tier: str  # "priority" | "scheduled"
    script_families: List[str] = Field(default_factory=list)
    stt_supported: bool
    translation_supported: bool
    llm_supported: bool
    sarvam_tts_supported: bool
    gateway_tts_supported: bool = False
    gateway_tts_engine: Optional[str] = None
    native_tts_fallback_available: bool
    stt_model: str = SAARAS_MODEL
    tts_model: Optional[str] = None
    default_sarvam_speaker: Optional[str] = None
    available_sarvam_speakers: List[str] = Field(default_factory=list)
    native_voice_candidates: List[str] = Field(default_factory=list)
    notes: Optional[str] = None


class LanguageDetectionResult(BaseModel):
    """Result of combining STT detection and Unicode script/code-mix analysis."""

    detected_language: str
    confidence: float = 0.0
    scripts_present: List[str] = Field(default_factory=list)
    is_code_mixed: bool = False
    secondary_languages: List[str] = Field(default_factory=list)
    source: str = "stt"  # "stt" | "script" | "preferred" | "default"


class LanguageSwitchIntent(BaseModel):
    """Detected explicit user request to change the conversation language."""

    requested: bool = False
    target_language: Optional[str] = None
    matched_phrase: Optional[str] = None


class TTSVoicePlan(BaseModel):
    """Concrete TTS routing plan returned to the voice pipeline and React client."""

    strategy: TTSStrategy
    language_code: str
    sarvam_tts_supported: bool
    sarvam_model: Optional[str] = None
    sarvam_speaker: Optional[str] = None
    native_fallback_enabled: bool = True
    native_voice_candidates: List[str] = Field(default_factory=list)
    allow_unrelated_voice: bool = False
    reason: Optional[str] = None


class SessionLanguageState(BaseModel):
    """Per-session language preferences preserving conversation context across switches."""

    session_id: str
    preferred_language: str = "auto"  # "auto" or canonical BCP-47
    last_detected_language: str = "en-IN"
    active_response_language: str = "en-IN"
    preferred_speaker: Optional[str] = None
    native_fallback_enabled: bool = True
    prefer_codemix_stt: bool = True
    switch_history: List[str] = Field(default_factory=list)


class TurnLanguageResolution(BaseModel):
    """Language and TTS routing decision for a single conversational turn."""

    input_language: str
    response_language: str
    stt_mode: STTMode
    is_code_mixed: bool
    secondary_languages: List[str] = Field(default_factory=list)
    language_switched: bool = False
    preserve_original_language: bool = True
    tts_plan: TTSVoicePlan
    prompt_directive: str


class EntityPreservationReport(BaseModel):
    """Verification report checking that identifiers, prices, dates, and names were preserved."""

    preserved: bool
    expected_tokens: List[str] = Field(default_factory=list)
    missing_tokens: List[str] = Field(default_factory=list)


def _classify_char_script(ch: str) -> Optional[str]:
    code = ord(ch)
    if 0x0900 <= code <= 0x097F:
        return "devanagari"
    if (0x0600 <= code <= 0x06FF) or (0x0750 <= code <= 0x077F) or (0xFB50 <= code <= 0xFEFF):
        return "perso_arabic"
    if 0x0A00 <= code <= 0x0A7F:
        return "gurmukhi"
    if 0x0980 <= code <= 0x09FF:
        return "bengali"
    if 0x0A80 <= code <= 0x0AFF:
        return "gujarati"
    if 0x0B00 <= code <= 0x0B7F:
        return "odia"
    if 0x0B80 <= code <= 0x0BFF:
        return "tamil"
    if 0x0C00 <= code <= 0x0C7F:
        return "telugu"
    if 0x0C80 <= code <= 0x0CFF:
        return "kannada"
    if 0x0D00 <= code <= 0x0D7F:
        return "malayalam"
    if 0x1C50 <= code <= 0x1C7F:
        return "ol_chiki"
    if 0xABC0 <= code <= 0xABFF:
        return "meitei"
    if (0x0041 <= code <= 0x005A) or (0x0061 <= code <= 0x007A):
        return "latin"
    return None


def _infer_roman_focus_language(text: str) -> Optional[str]:
    """Infer likely primary focus language when speakers use Romanized regional words."""
    if _ROMAN_KASHMIRI_RE.search(text or ""):
        return "ks-IN"
    if _ROMAN_DOGRI_RE.search(text or ""):
        return "doi-IN"
    if _ROMAN_PUNJABI_RE.search(text or ""):
        return "pa-IN"
    if _ROMAN_URDU_RE.search(text or ""):
        return "ur-IN"
    return None


_FOCUS_SCRIPT_GUIDANCE: Dict[str, str] = {
    "ks-IN": (
        " Write naturally in Kashmiri (کٲشُر Perso-Arabic script by default, matching Devanagari only if the user wrote Devanagari) "
        "using warm, respectful Kashmiri phrasing (Adaab / plural polite verb forms) without English filler words."
    ),
    "ur-IN": (
        " Write naturally in polite conversational Urdu (اردو Perso-Arabic script, never Devanagari Hindi), "
        "using courteous Aap / Adaab phrasing."
    ),
    "doi-IN": (
        " Write naturally in crisp conversational Dogri (डोगरी Devanagari script, 1 to 2 short spoken sentences) "
        "with warm Duggar phrasing (तुस / किन्ने). Refer to the region as जम्मू ते कश्मीर (only say कश्मीर when referring specifically to Kashmir clusters). "
        "Never repeat English terms or acronyms in parentheses (such as (GI) or (Laser QR)) and call catalog/order tools before stating prices."
    ),
    "pa-IN": (
        " Write naturally in conversational Punjabi (ਪੰਜਾਬੀ Gurmukhi script) with respectful ਤੁਸੀਂ phrasing "
        "ready for natural Punjabi voice playback."
    ),
}


def analyze_scripts(text: str) -> Dict[str, int]:
    """Count non-whitespace characters per Unicode script family."""
    counts: Dict[str, int] = {}
    for ch in text or "":
        script = _classify_char_script(ch)
        if script:
            counts[script] = counts.get(script, 0) + 1
    return counts


class LanguageManager:
    """Central registry and orchestration engine for multilingual HunarLink conversations."""

    def __init__(
        self,
        *,
        provider_capabilities: Optional[ProviderCapabilities] = None,
        native_fallback_enabled: bool = True,
        gateway_tts_engines: Optional[Dict[str, str]] = None,
    ) -> None:
        self._native_fallback_enabled = native_fallback_enabled
        self._gateway_tts_engines = dict(gateway_tts_engines or {})
        self._registry: Dict[str, LanguageCapability] = self._build_registry(provider_capabilities)

    def _build_registry(
        self,
        provider_capabilities: Optional[ProviderCapabilities],
    ) -> Dict[str, LanguageCapability]:
        ordered_codes: List[str] = list(PRIORITY_LANGUAGE_ORDER)
        for code in sorted(SAARAS_V4_LANGUAGE_META.keys()):
            if code not in ordered_codes:
                ordered_codes.append(code)

        registry: Dict[str, LanguageCapability] = {}
        for code in ordered_codes:
            name, native_name = SAARAS_V4_LANGUAGE_META[code]
            provider_entry = (
                provider_capabilities.languages.get(code)
                if provider_capabilities is not None
                else None
            )
            stt_ok = provider_entry.stt_supported if provider_entry else True
            translation_ok = provider_entry.translation_supported if provider_entry else True
            sarvam_tts_ok = (
                provider_entry.tts_supported
                if provider_entry
                else (code in BULBUL_V4_SUPPORTED_LANGUAGES)
            )
            default_speaker = (
                provider_entry.default_tts_speaker
                if provider_entry
                else BULBUL_V4_DEFAULT_SPEAKER_BY_LANG.get(code)
            )
            speakers = list(BULBUL_V4_SPEAKERS_BY_LANG.get(code, ()))
            if default_speaker and default_speaker not in speakers:
                speakers.insert(0, default_speaker)

            base_subtag = code.split("-")[0]
            native_candidates = list(_NATIVE_VOICE_CANDIDATES.get(code, (code, base_subtag)))

            gateway_engine = None if sarvam_tts_ok else self._gateway_tts_engines.get(code)
            stt_model_name = (
                provider_capabilities.stt_model if provider_capabilities else SAARAS_MODEL
            )
            tts_model_name = (
                provider_capabilities.tts_model if provider_capabilities else BULBUL_MODEL
            )
            notes = None
            if not sarvam_tts_ok and gateway_engine:
                notes = (
                    f"{name} ({code}) uses {stt_model_name} STT + Gemini LLM, and gateway fallback TTS "
                    f"({gateway_engine}) because {tts_model_name} does not support {code}."
                )
            elif not sarvam_tts_ok:
                notes = (
                    f"{name} ({code}) is supported by {stt_model_name} STT and Gemini LLM, "
                    f"but NOT by {tts_model_name} TTS; route to browser Web Speech API fallback."
                )

            registry[code] = LanguageCapability(
                language_code=code,
                language_name=name,
                native_name=native_name,
                priority_tier="priority" if code in PRIORITY_LANGUAGE_ORDER else "scheduled",
                script_families=list(_SCRIPT_FAMILIES_BY_LANG.get(code, ("latin",))),
                stt_supported=stt_ok,
                translation_supported=translation_ok,
                llm_supported=True,
                sarvam_tts_supported=sarvam_tts_ok,
                gateway_tts_supported=bool(gateway_engine),
                gateway_tts_engine=gateway_engine,
                native_tts_fallback_available=self._native_fallback_enabled,
                stt_model=stt_model_name,
                tts_model=tts_model_name if sarvam_tts_ok else None,
                default_sarvam_speaker=default_speaker if sarvam_tts_ok else None,
                available_sarvam_speakers=speakers if sarvam_tts_ok else [],
                native_voice_candidates=native_candidates,
                notes=notes,
            )
        return registry

    def get_capability(self, language_code: str) -> Optional[LanguageCapability]:
        """Look up exact capability entry after alias normalization."""
        canonical = canonicalize_language_code(language_code)
        return self._registry.get(canonical)

    def list_capabilities(self, *, priority_only: bool = False) -> List[LanguageCapability]:
        """Return ordered language capability entries (priority 6 first, then scheduled)."""
        entries = list(self._registry.values())
        if priority_only:
            return [e for e in entries if e.priority_tier == "priority"]
        return entries

    def is_supported_language(self, language_code: str) -> bool:
        canonical = canonicalize_language_code(language_code)
        return canonical in self._registry

    def normalize_or_default(self, language_code: Optional[str], default: str = "en-IN") -> str:
        """Normalize BCP-47/alias code or return `auto` / fallback default if unsupported."""
        raw = (language_code or "").strip()
        if not raw or raw.lower() in {"auto", "unknown"}:
            return "auto"
        canonical = canonicalize_language_code(raw)
        if canonical in self._registry:
            return canonical
        return default

    def detect_spoken_language(
        self,
        text: str,
        *,
        stt_detected_language: Optional[str] = None,
        stt_confidence: Optional[float] = None,
        fallback_language: str = "en-IN",
    ) -> LanguageDetectionResult:
        """Detect language and code-mixing from STT output + Unicode script heuristics."""
        script_counts = analyze_scripts(text)
        scripts_present = list(script_counts.keys())
        non_latin_scripts = [s for s in scripts_present if s != "latin"]
        has_latin = "latin" in script_counts
        has_roman_indic_hints = bool(_ROMAN_INDIC_HINTS_RE.search(text or ""))

        stt_canonical: Optional[str] = None
        if stt_detected_language and stt_detected_language.lower() not in {"auto", "unknown"}:
            candidate = canonicalize_language_code(stt_detected_language)
            if candidate in self._registry:
                stt_canonical = candidate

        # 1. Determine primary detected language, disambiguating regional languages that share
        #    Devanagari (Dogri/Hindi) or Perso-Arabic (Kashmiri/Urdu) even when STT returns hi-IN/ur-IN.
        detected = stt_canonical
        source = "stt"
        confidence = float(stt_confidence or (0.85 if stt_canonical else 0.0))

        if detected == "hi-IN" and "devanagari" in script_counts and _DOGRI_DEVANAGARI_RE.search(text or ""):
            detected = "doi-IN"
            source = "stt+script"
            confidence = max(confidence, 0.86)
        elif (
            detected == "ur-IN"
            and "perso_arabic" in script_counts
            and (_KASHMIRI_PERSO_CHARS_RE.search(text or "") or _KASHMIRI_PERSO_LEXICAL_RE.search(text or ""))
        ):
            detected = "ks-IN"
            source = "stt+script"
            confidence = max(confidence, 0.88)

        if detected is None:
            if "gurmukhi" in script_counts:
                detected = "pa-IN"
                source = "script"
                confidence = 0.9
            elif "perso_arabic" in script_counts:
                if _KASHMIRI_PERSO_CHARS_RE.search(text or "") or _KASHMIRI_PERSO_LEXICAL_RE.search(text or ""):
                    detected = "ks-IN"
                    confidence = 0.88
                else:
                    detected = fallback_language if fallback_language in {"ur-IN", "ks-IN", "sd-IN"} else "ur-IN"
                    confidence = 0.82
                source = "script"
            elif "devanagari" in script_counts:
                if _DOGRI_DEVANAGARI_RE.search(text or ""):
                    detected = "doi-IN"
                    confidence = 0.86
                else:
                    detected = (
                        fallback_language
                        if fallback_language in {"hi-IN", "doi-IN", "ks-IN", "mr-IN", "ne-IN", "kok-IN", "sa-IN", "mai-IN", "brx-IN"}
                        else "hi-IN"
                    )
                    confidence = 0.8
                source = "script"
            elif "bengali" in script_counts:
                detected = fallback_language if fallback_language in {"bn-IN", "as-IN", "mni-IN"} else "bn-IN"
                source = "script"
                confidence = 0.85
            elif "gujarati" in script_counts:
                detected = "gu-IN"
                source = "script"
                confidence = 0.9
            elif "odia" in script_counts:
                detected = "od-IN"
                source = "script"
                confidence = 0.9
            elif "tamil" in script_counts:
                detected = "ta-IN"
                source = "script"
                confidence = 0.9
            elif "telugu" in script_counts:
                detected = "te-IN"
                source = "script"
                confidence = 0.9
            elif "kannada" in script_counts:
                detected = "kn-IN"
                source = "script"
                confidence = 0.9
            elif "malayalam" in script_counts:
                detected = "ml-IN"
                source = "script"
                confidence = 0.9
            elif has_roman_indic_hints:
                detected = (
                    _infer_roman_focus_language(text)
                    or (
                        fallback_language
                        if fallback_language in PRIORITY_LANGUAGE_ORDER and fallback_language != "en-IN"
                        else "hi-IN"
                    )
                )
                source = "script"
                confidence = 0.68
            else:
                detected = self.normalize_or_default(fallback_language, default="en-IN")
                if detected == "auto":
                    detected = "en-IN"
                source = "default"
                confidence = 0.5

        # 2. Detect code-mixing (e.g., Indic script + English words, or Romanized Hinglish + English)
        is_code_mixed = False
        secondary_languages: List[str] = []

        if non_latin_scripts and has_latin:
            # Exclude pure GI/Order IDs from triggering false code-mix when Latin tokens are only IDs
            stripped_ids = _ORDER_ID_RE.sub("", _GI_ID_RE.sub("", text or ""))
            stripped_scripts = analyze_scripts(stripped_ids)
            if stripped_scripts.get("latin", 0) >= 3:
                is_code_mixed = True
                if detected != "en-IN":
                    secondary_languages.append("en-IN")
        elif detected != "en-IN" and has_latin and not non_latin_scripts:
            is_code_mixed = True
            secondary_languages.append("en-IN")
        elif detected == "en-IN" and has_roman_indic_hints:
            is_code_mixed = True
            secondary_languages.append(_infer_roman_focus_language(text) or "hi-IN")

        return LanguageDetectionResult(
            detected_language=detected,
            confidence=min(1.0, max(0.0, confidence)),
            scripts_present=scripts_present,
            is_code_mixed=is_code_mixed,
            secondary_languages=secondary_languages,
            source=source,
        )

    def detect_language_switch_request(self, text: str) -> LanguageSwitchIntent:
        """Detect explicit user intent to switch response language during conversation."""
        cleaned = (text or "").strip()
        if not cleaned:
            return LanguageSwitchIntent(requested=False)

        if not _SWITCH_VERB_RE.search(cleaned):
            # Also match short direct commands like "Kashmiri please", "اردو میں", "ਪੰਜਾਬੀ ਵਿੱਚ", "डोगरी विच"
            short_direct = re.match(
                r"^(?:in\s+)?([a-zA-Z\u0900-\u0D7F\u0600-\u06FF]+)"
                r"(?:\s+(?:please|mein|me|vich|ich|ch|منٛز|میں|ਵਿੱਚ|विच|च))?[.!?।॥۔؟]*$",
                cleaned,
                re.IGNORECASE,
            )
            if not short_direct:
                return LanguageSwitchIntent(requested=False)
            candidate_name = short_direct.group(1).lower()
            target = _LANGUAGE_SWITCH_NAME_ALIASES.get(candidate_name)
            if target:
                return LanguageSwitchIntent(
                    requested=True,
                    target_language=target,
                    matched_phrase=short_direct.group(0),
                )
            return LanguageSwitchIntent(requested=False)

        lowered = cleaned.lower()
        for alias, code in _LANGUAGE_SWITCH_NAME_ALIASES.items():
            if alias.isascii():
                match = re.search(rf"\b{re.escape(alias)}\b", lowered)
                if not match:
                    continue
                prefix = lowered[: match.start()]
                suffix = lowered[match.end() :]
                # Guard against "talk about Kashmiri crafts" where Kashmiri modifies a craft noun
                if re.search(r"\babout\s*$", prefix) or _CRAFT_NOUN_AFTER_LANG_RE.match(suffix.strip()):
                    continue
                return LanguageSwitchIntent(
                    requested=True,
                    target_language=code,
                    matched_phrase=alias,
                )
            elif alias in cleaned:
                return LanguageSwitchIntent(
                    requested=True,
                    target_language=code,
                    matched_phrase=alias,
                )

        return LanguageSwitchIntent(requested=False)

    def switch_language(
        self,
        state: SessionLanguageState,
        target_language: str,
        *,
        preferred_speaker: Optional[str] = None,
    ) -> SessionLanguageState:
        """Explicitly switch a session's preferred language while keeping conversation intact."""
        normalized = self.normalize_or_default(target_language, default="")
        if not normalized:
            raise ValueError(f"Unsupported language '{target_language}'.")

        state.preferred_language = normalized
        if normalized != "auto":
            state.active_response_language = normalized
        if preferred_speaker is not None:
            state.preferred_speaker = preferred_speaker.strip().lower() or None
        elif normalized == "auto":
            state.preferred_speaker = None
        else:
            # Clear speaker override if it belonged to a different regional language prefix
            cap = self._registry.get(normalized)
            if state.preferred_speaker and cap and state.preferred_speaker not in cap.available_sarvam_speakers:
                state.preferred_speaker = None
        state.switch_history.append(normalized)
        return state

    def select_stt_mode(
        self,
        *,
        language_code: str,
        translate_to_english: bool = False,
        transliterate: bool = False,
        prefer_codemix: bool = True,
    ) -> STTMode:
        """Choose Saaras v4 mode while avoiding unnecessary translation."""
        if translate_to_english:
            return STTMode.TRANSLATE
        if transliterate:
            return STTMode.TRANSLIT
        if prefer_codemix and language_code != "en-IN":
            return STTMode.CODEMIX
        return STTMode.TRANSCRIBE

    def resolve_tts_plan(
        self,
        language_code: str,
        *,
        preferred_speaker: Optional[str] = None,
        native_fallback_enabled: Optional[bool] = None,
        is_code_mixed: bool = False,
    ) -> TTSVoicePlan:
        """Determine whether to synthesize via Sarvam Bulbul v4 Flash or Web Speech API fallback."""
        canonical = self.normalize_or_default(language_code, default="en-IN")
        if canonical == "auto":
            canonical = "en-IN"
        cap = self._registry[canonical]
        fallback_enabled = (
            self._native_fallback_enabled
            if native_fallback_enabled is None
            else native_fallback_enabled
        )

        if cap.sarvam_tts_supported:
            speaker = (preferred_speaker or "").strip().lower() or None
            if speaker:
                # Reject malformed legacy v3 names or personas scoped explicitly to another language
                if "_" not in speaker:
                    speaker = None
                elif cap.available_sarvam_speakers and speaker not in cap.available_sarvam_speakers:
                    lang_tag = canonical.split("-")[0].lower()
                    in_other_lang = any(
                        code != canonical and speaker in entry.available_sarvam_speakers
                        for code, entry in self._registry.items()
                    )
                    if in_other_lang and f"_{lang_tag}_" not in speaker and "_enhi_" not in speaker:
                        speaker = None
            if not speaker:
                if is_code_mixed and canonical == "hi-IN":
                    speaker = "simran_enhi_customer"
                else:
                    speaker = cap.default_sarvam_speaker
            return TTSVoicePlan(
                strategy=TTSStrategy.SARVAM_TTS,
                language_code=canonical,
                sarvam_tts_supported=True,
                sarvam_model=cap.tts_model,
                sarvam_speaker=speaker,
                native_fallback_enabled=fallback_enabled,
                native_voice_candidates=list(cap.native_voice_candidates),
                allow_unrelated_voice=False,
            )

        if cap.gateway_tts_supported and cap.gateway_tts_engine:
            return TTSVoicePlan(
                strategy=TTSStrategy.GATEWAY_FALLBACK,
                language_code=canonical,
                sarvam_tts_supported=False,
                sarvam_model=cap.gateway_tts_engine,
                sarvam_speaker=None,
                native_fallback_enabled=fallback_enabled,
                native_voice_candidates=list(cap.native_voice_candidates),
                allow_unrelated_voice=False,
                reason=(
                    f"{cap.language_name} ({canonical}) is routed through installed regional gateway TTS "
                    f"engine '{cap.gateway_tts_engine}'."
                ),
            )

        if fallback_enabled:
            return TTSVoicePlan(
                strategy=TTSStrategy.NATIVE_FALLBACK,
                language_code=canonical,
                sarvam_tts_supported=False,
                sarvam_model=None,
                sarvam_speaker=None,
                native_fallback_enabled=True,
                native_voice_candidates=list(cap.native_voice_candidates),
                allow_unrelated_voice=False,
                reason=(
                    f"{cap.language_name} ({canonical}) is not supported by Sarvam {BULBUL_MODEL}; "
                    "attempting native browser speechSynthesis with strict same-language voice matching."
                ),
            )

        return TTSVoicePlan(
            strategy=TTSStrategy.TEXT_ONLY,
            language_code=canonical,
            sarvam_tts_supported=False,
            sarvam_model=None,
            sarvam_speaker=None,
            native_fallback_enabled=False,
            native_voice_candidates=[],
            allow_unrelated_voice=False,
            reason=(
                f"{cap.language_name} ({canonical}) has no Sarvam TTS support and native fallback is disabled."
            ),
        )

    def resolve_turn_language(
        self,
        state: SessionLanguageState,
        user_text: str,
        *,
        stt_detected_language: Optional[str] = None,
        stt_confidence: Optional[float] = None,
        translate_requested: bool = False,
    ) -> TurnLanguageResolution:
        """Resolve input/response languages, mid-turn switches, STT mode, and TTS routing."""
        switch_intent = self.detect_language_switch_request(user_text)
        language_switched = False
        if switch_intent.requested and switch_intent.target_language:
            self.switch_language(state, switch_intent.target_language)
            language_switched = True

        detection = self.detect_spoken_language(
            user_text,
            stt_detected_language=stt_detected_language,
            stt_confidence=stt_confidence,
            fallback_language=state.last_detected_language,
        )
        state.last_detected_language = detection.detected_language

        if state.preferred_language != "auto":
            response_lang = state.preferred_language
        else:
            response_lang = detection.detected_language

        state.active_response_language = response_lang
        stt_mode = self.select_stt_mode(
            language_code=response_lang,
            translate_to_english=translate_requested,
            prefer_codemix=state.prefer_codemix_stt,
        )
        tts_plan = self.resolve_tts_plan(
            response_lang,
            preferred_speaker=state.preferred_speaker,
            native_fallback_enabled=state.native_fallback_enabled,
            is_code_mixed=detection.is_code_mixed,
        )
        directive = self.build_language_prompt_directive(
            response_language=response_lang,
            input_language=detection.detected_language,
            is_code_mixed=detection.is_code_mixed,
            secondary_languages=detection.secondary_languages,
        )

        return TurnLanguageResolution(
            input_language=detection.detected_language,
            response_language=response_lang,
            stt_mode=stt_mode,
            is_code_mixed=detection.is_code_mixed,
            secondary_languages=detection.secondary_languages,
            language_switched=language_switched,
            preserve_original_language=True,
            tts_plan=tts_plan,
            prompt_directive=directive,
        )

    def build_language_prompt_directive(
        self,
        *,
        response_language: str,
        input_language: str,
        is_code_mixed: bool,
        secondary_languages: Sequence[str] = (),
    ) -> str:
        """Build strict LLM instruction preserving language, code-mix, and protected entities."""
        cap = self._registry.get(response_language)
        lang_label = f"{cap.language_name} ({cap.native_name}, {response_language})" if cap else response_language
        script_guidance = _FOCUS_SCRIPT_GUIDANCE.get(response_language, "")

        code_mix_note = ""
        if is_code_mixed:
            sec = ", ".join(secondary_languages) if secondary_languages else "English"
            code_mix_note = (
                f" The user used natural code-mixed speech ({input_language} + {sec}); "
                "respond naturally without forcing rigid translation when common HunarLink/English terms fit."
            )

        return (
            f"Respond strictly in {lang_label}.{script_guidance}{code_mix_note} "
            "Do NOT translate or alter exact product titles, artisan/seller names, "
            "Jammu and Kashmir cluster locations, GI tags (e.g., GI-JK-PASH-8821), order IDs (e.g., HL-ORD-...), "
            "prices in INR (₹), quantities, or dates."
        )

    @staticmethod
    def extract_protected_entities(
        text: str,
        *,
        extra_protected_names: Sequence[str] = (),
    ) -> List[str]:
        """Extract GI IDs, order IDs, prices, quantities, dates, locations, and provided names."""
        tokens: List[str] = []
        seen: Set[str] = set()

        def _add(val: str) -> None:
            cleaned = val.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                tokens.append(cleaned)

        for pattern in (_ORDER_ID_RE, _GI_ID_RE, _PRICE_RE, _QUANTITY_RE, _DATE_RE):
            for match in pattern.findall(text or ""):
                _add(match)

        for loc in _KNOWN_LOCATIONS:
            if re.search(rf"\b{re.escape(loc)}\b", text or "", re.IGNORECASE):
                _add(loc)

        for name in extra_protected_names:
            if name and name in (text or ""):
                _add(name)

        return tokens

    @classmethod
    def verify_entity_preservation(
        cls,
        source_text: str,
        response_text: str,
        *,
        extra_protected_names: Sequence[str] = (),
    ) -> EntityPreservationReport:
        """Check that critical identifiers, prices, quantities, dates, and names survive response generation."""
        expected = cls.extract_protected_entities(
            source_text,
            extra_protected_names=extra_protected_names,
        )
        normalized_response = re.sub(r"\s+", " ", (response_text or "")).lower()
        missing: List[str] = []
        for token in expected:
            norm_tok = re.sub(r"\s+", " ", token).lower()
            if norm_tok not in normalized_response:
                missing.append(token)
        return EntityPreservationReport(
            preserved=len(missing) == 0,
            expected_tokens=expected,
            missing_tokens=missing,
        )
