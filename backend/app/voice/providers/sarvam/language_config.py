"""Verified Sarvam AI language codes, speaker catalog, and model capability registries.

Every language code, model identifier, and speaker ID in this module is derived
directly from the installed `sarvamai` SDK (`0.1.50`) and `docs.sarvam.ai`.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..base import LanguageSupportEntry, ProviderCapabilities
from .exceptions import SarvamBadRequestError, SarvamUnsupportedLanguageError

SAARAS_MODEL = "saaras:v4"
BULBUL_MODEL = "bulbul:v4-flash"

# Saaras v4 supports all 22 Indian scheduled languages + English (23 total)
SAARAS_V4_LANGUAGE_META: Dict[str, Tuple[str, str]] = {
    "hi-IN": ("Hindi", "हिन्दी"),
    "en-IN": ("English (India)", "English"),
    "pa-IN": ("Punjabi", "ਪੰਜਾਬੀ"),
    "ur-IN": ("Urdu", "اردو"),
    "ks-IN": ("Kashmiri", "کٲشُر / कॉशुर"),
    "doi-IN": ("Dogri", "डोगरी"),
    "bn-IN": ("Bengali", "বাংলা"),
    "ta-IN": ("Tamil", "தமிழ்"),
    "te-IN": ("Telugu", "తెలుగు"),
    "gu-IN": ("Gujarati", "ગુજરાતી"),
    "kn-IN": ("Kannada", "ಕನ್ನಡ"),
    "ml-IN": ("Malayalam", "മലയാളം"),
    "mr-IN": ("Marathi", "मराठी"),
    "od-IN": ("Odia", "ଓଡ଼ିଆ"),
    "as-IN": ("Assamese", "অসমীয়া"),
    "ne-IN": ("Nepali", "नेपाली"),
    "kok-IN": ("Konkani", "कोंकणी"),
    "sd-IN": ("Sindhi", "سنڌي / सिन्धी"),
    "sa-IN": ("Sanskrit", "संस्कृतम्"),
    "sat-IN": ("Santali", "ᱥᱟᱱᱛᱟᱲᱤ"),
    "mni-IN": ("Manipuri", "মৈতৈলোন্"),
    "brx-IN": ("Bodo", "बड़ो"),
    "mai-IN": ("Maithili", "मैथिली"),
}

# Bulbul v4 Flash natively supports 11 languages ONLY.
# Dogri (doi-IN), Kashmiri (ks-IN), Urdu (ur-IN), and the other 9 scheduled languages
# are NOT supported by Bulbul v4 Flash and must fall back to browser Web Speech API.
BULBUL_V4_SUPPORTED_LANGUAGES: frozenset[str] = frozenset(
    {
        "bn-IN",
        "en-IN",
        "gu-IN",
        "hi-IN",
        "kn-IN",
        "ml-IN",
        "mr-IN",
        "od-IN",
        "pa-IN",
        "ta-IN",
        "te-IN",
    }
)

# Verified Bulbul v4 Flash persona speakers extracted from `sarvamai.types.text_to_speech_speaker`.
# Note: `ml-IN` and `od-IN` have no language-suffixed persona names in SDK 0.1.50; per Sarvam docs,
# any v4-flash persona works across the 11 supported languages, so `shubh_enhi_ads` (the official
# v4-flash default) is used for those two unless overridden.
BULBUL_V4_DEFAULT_SPEAKER_BY_LANG: Dict[str, str] = {
    "hi-IN": "kavya_hi_conversational",
    "en-IN": "simran_en_customer",
    "pa-IN": "anand_pa_conversation",
    "bn-IN": "roopa_bn_conversational",
    "gu-IN": "pooja_gu_conversational",
    "kn-IN": "chaitra_kn_conversation",
    "mr-IN": "ishita_mr_conversational",
    "ta-IN": "gokul_ta_narration",
    "te-IN": "kavitha_te_conversation",
    "ml-IN": "shubh_enhi_ads",
    "od-IN": "shubh_enhi_ads",
}

BULBUL_V4_SPEAKERS_BY_LANG: Dict[str, Tuple[str, ...]] = {
    "hi-IN": (
        "kavya_hi_conversational",
        "aayan_hi_conversational",
        "shubh_hi_ecomm",
        "suchitra_hi_ecomm",
        "vandana_hi_ecomm",
        "simran_hi_assistant",
        "sanchita_hi_assistant",
        "shreya_hi_conversational",
        "tarun_hi_conversational",
        "simran_enhi_customer",
        "ishita_enhi_customer",
        "shubh_enhi_ads",
    ),
    "en-IN": (
        "simran_en_customer",
        "ishita_en_customer",
        "dev_en_conversational",
        "simran_en_conversation",
        "shubh_en_narration",
        "shalini_en_customer",
        "amelia_en_conversational",
        "sophia_en_conversational",
        "shubh_enhi_ads",
    ),
    "pa-IN": (
        "anand_pa_conversation",
        "anand_pa_customer",
        "harpreet_pa_narration",
        "jaspal_pa_banking",
    ),
    "bn-IN": (
        "roopa_bn_conversational",
        "arnab_bn_conversation",
        "bimal_bn_suspense",
    ),
    "gu-IN": (
        "pooja_gu_conversational",
        "pooja_gu_customer",
        "bhavik_gu_conversation",
    ),
    "kn-IN": (
        "chaitra_kn_conversation",
        "chetan_kn_conversation",
        "chaitra_kn_narration",
    ),
    "mr-IN": (
        "ishita_mr_conversational",
        "nilesh_mr_conversation",
        "mrunal_mr_narration",
    ),
    "ta-IN": (
        "gokul_ta_narration",
        "vijay_ta_narration",
        "aravind_ta_ads",
    ),
    "te-IN": (
        "kavitha_te_conversation",
        "pooja_te_conversation",
        "tarun_te_narration",
    ),
    "ml-IN": ("shubh_enhi_ads",),
    "od-IN": ("shubh_enhi_ads",),
}

# Verified HunarLink craft/cluster keyterms for Saaras v4 biasing (<= 50 terms, <= 64 chars each)
HUNARLINK_DOMAIN_KEYTERMS: Tuple[str, ...] = (
    "HunarLink",
    "HunarSathi",
    "Kashmiri",
    "Koshur",
    "Urdu",
    "Dogri",
    "Punjabi",
    "Pashmina",
    "Changthangi",
    "Kani",
    "Jamawar",
    "Sozni",
    "Walnut Woodcarving",
    "Papier-Mache",
    "Sakhta",
    "Naqashi",
    "Silk Rug",
    "Talim",
    "Tujis",
    "Chashm-e-Bulbul",
    "Srinagar",
    "Anantnag",
    "Budgam",
    "Kanihama",
    "Zadibal",
    "Baramulla",
    "Jammu",
    "Basohli",
    "Kishtwar",
    "Ladakh",
    "GI Tag",
    "Craft Passport",
    "Escrow",
    "Wholesale",
    "MOQ",
)

# Canonicalize lowercase or legacy alias tags to official Sarvam BCP-47 codes
_LANGUAGE_ALIASES: Dict[str, str] = {
    "auto": "auto",
    "unknown": "unknown",
    "hi": "hi-IN",
    "hi-in": "hi-IN",
    "en": "en-IN",
    "en-in": "en-IN",
    "en-us": "en-IN",
    "pa": "pa-IN",
    "pa-in": "pa-IN",
    "ur": "ur-IN",
    "ur-in": "ur-IN",
    "ks": "ks-IN",
    "ks-in": "ks-IN",
    "doi": "doi-IN",
    "doi-in": "doi-IN",
    "od": "od-IN",
    "od-in": "od-IN",
    "or": "od-IN",
    "or-in": "od-IN",
}
for _code in SAARAS_V4_LANGUAGE_META:
    _LANGUAGE_ALIASES[_code.lower()] = _code
    _LANGUAGE_ALIASES[_code.split("-")[0].lower()] = _code


def canonicalize_language_code(language_code: Optional[str]) -> str:
    """Normalize aliases (e.g. `hi`, `or-IN`, `auto`) into canonical BCP-47 or `auto`/`unknown`."""
    raw = (language_code or "auto").strip()
    if not raw:
        return "auto"
    lowered = raw.lower()
    if lowered in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[lowered]
    return raw


def to_sarvam_stt_language_code(language_code: Optional[str], *, for_realtime_ws: bool) -> str:
    """Translate canonical code into the exact query value expected by each Sarvam STT endpoint.

    - `/speech-to-text` (REST) and `/speech-to-text/ws` expect `unknown` for auto-detect and `od-IN` for Odia.
    - `/speech-to-text-realtime/ws` expects `auto` for auto-detect and `or-IN` for Odia.
    """
    canonical = canonicalize_language_code(language_code)
    if canonical in ("auto", "unknown"):
        return "auto" if for_realtime_ws else "unknown"
    if canonical not in SAARAS_V4_LANGUAGE_META:
        raise SarvamUnsupportedLanguageError(canonical, SAARAS_MODEL)
    if for_realtime_ws and canonical == "od-IN":
        return "or-IN"
    return canonical


def is_sarvam_tts_supported(language_code: str) -> bool:
    """Return True only if Bulbul v4 Flash natively supports the canonical BCP-47 language."""
    canonical = canonicalize_language_code(language_code)
    return canonical in BULBUL_V4_SUPPORTED_LANGUAGES


def resolve_tts_language_and_speaker(
    language_code: str,
    speaker: Optional[str] = None,
    *,
    default_speaker_overrides: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    """Validate TTS language support and resolve an explicit Bulbul speaker persona."""
    canonical = canonicalize_language_code(language_code)
    if canonical in ("auto", "unknown") or canonical not in BULBUL_V4_SUPPORTED_LANGUAGES:
        raise SarvamUnsupportedLanguageError(canonical, BULBUL_MODEL)

    chosen = (speaker or "").strip().lower()
    if not chosen and default_speaker_overrides:
        chosen = (default_speaker_overrides.get(canonical) or "").strip().lower()
    if not chosen:
        chosen = BULBUL_V4_DEFAULT_SPEAKER_BY_LANG[canonical]

    # Bulbul v4 Flash requires `<name>_<lang>_<style>` persona IDs; single-token v3 names fail with 400.
    if "_" not in chosen:
        raise SarvamBadRequestError(
            f"Speaker '{chosen}' is not a valid Bulbul v4 Flash persona ID (expected `<name>_<lang>_<style>`).",
            error_code="invalid_tts_speaker",
        )
    return canonical, chosen


def validate_keyterms(keyterms: Optional[List[str]]) -> Optional[List[str]]:
    """Enforce Sarvam Saaras v4 keyterm constraints (<=50 items, <=64 chars each)."""
    if not keyterms:
        return None
    cleaned: List[str] = []
    for raw in keyterms:
        term = (raw or "").strip()
        if not term:
            continue
        if len(term) > 64:
            term = term[:64].strip()
        cleaned.append(term)
        if len(cleaned) >= 50:
            break
    return cleaned or None


def build_sarvam_capabilities(
    *,
    stt_model: str = SAARAS_MODEL,
    tts_model: str = BULBUL_MODEL,
    default_speaker_overrides: Optional[Dict[str, str]] = None,
) -> ProviderCapabilities:
    """Build capability registry for Sarvam AI using configured STT/TTS models and default speakers."""
    resolved_stt = (stt_model or SAARAS_MODEL).strip()
    resolved_tts = (tts_model or BULBUL_MODEL).strip()
    overrides = default_speaker_overrides or {}
    languages: Dict[str, LanguageSupportEntry] = {}
    for code, (name, native) in SAARAS_V4_LANGUAGE_META.items():
        tts_ok = code in BULBUL_V4_SUPPORTED_LANGUAGES
        notes = None if tts_ok else f"STT supported by {resolved_stt}; TTS uses gateway fallback or browser voice."
        default_speaker = (
            (overrides.get(code) or BULBUL_V4_DEFAULT_SPEAKER_BY_LANG.get(code) or "").strip() or None
            if tts_ok
            else None
        )
        languages[code] = LanguageSupportEntry(
            language_code=code,
            language_name=name,
            native_name=native,
            stt_supported=True,
            translation_supported=True,
            tts_supported=tts_ok,
            default_tts_speaker=default_speaker,
            notes=notes,
        )

    return ProviderCapabilities(
        provider_name="sarvam",
        stt_model=resolved_stt,
        tts_model=resolved_tts,
        auto_language_detection=True,
        streaming_stt_supported=True,
        streaming_tts_supported=True,
        languages=languages,
    )
