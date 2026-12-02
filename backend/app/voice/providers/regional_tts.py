"""Installed & remote regional TTS backends for non-Sarvam languages (Urdu edge-tts, Dogri MMS ONNX, Kashmiri Matcha)."""

from __future__ import annotations

from array import array
import asyncio
import importlib.util
import io
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple
import unicodedata
import wave

from ..config import VoiceSettings, get_voice_settings
from .base import TTSAudioFormat

logger = logging.getLogger(__name__)


def _pcm16_to_wav_bytes(pcm_bytes: bytes, *, sample_rate: int, channels: int = 1) -> bytes:
    """Wrap raw signed 16-bit little-endian PCM bytes in a standard RIFF WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _wav_bytes_to_pcm16(wav_bytes: bytes) -> Tuple[int, bytes]:
    """Extract sample rate and raw PCM16 frames from a RIFF WAV payload."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        return int(wf.getframerate() or 22050), wf.readframes(wf.getnframes())


def _split_tts_sentences(text: str, *, max_chars: int = 180) -> List[str]:
    """Split text into natural sentence/clause segments for faster progressive TTS streaming."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?।॥۔؟])\s+", cleaned) if p.strip()]
    if not parts:
        parts = [cleaned]
    bounded: List[str] = []
    for raw_part in parts:
        subparts = (
            [c.strip() for c in re.split(r"(?<=[,،؛;])\s+", raw_part) if c.strip()]
            if len(raw_part) > max_chars
            else [raw_part]
        )
        for part in subparts:
            while len(part) > max_chars:
                cut = part.rfind(" ", 20, max_chars)
                if cut == -1:
                    cut = max_chars
                bounded.append(part[:cut].strip())
                part = part[cut:].lstrip()
            if part:
                bounded.append(part)
    return bounded


def _iter_aligned_pcm_slices(pcm_bytes: bytes, *, target_bytes: int = 32768) -> List[bytes]:
    """Slice PCM16 bytes into sample-aligned chunks while keeping multi-chunk framing intact."""
    if not pcm_bytes:
        return []
    if len(pcm_bytes) <= 4096:
        return [pcm_bytes]
    step = target_bytes if len(pcm_bytes) >= target_bytes * 2 else max(4096, ((len(pcm_bytes) // 2) + 1) & ~1)
    step = max(2, step - (step % 2))
    return [pcm_bytes[off : off + step] for off in range(0, len(pcm_bytes), step)]


_DOGRI_ENGINE_CACHE: Dict[Tuple[str, str, int], Any] = {}
_DOGRI_ENGINE_CACHE_LOCK = threading.Lock()

# Valid Devanagari & pause characters accepted by `mms-dgo/tokens.txt` (excluding noise digit '4').
_DGO_ALLOWED_CHARS = frozenset(
    " \u0947\u093e\u0928\u0930\u0915\u0926\u0940\u0924\u0938\u0902\u094d\u0932"
    "\u092a\u092e\u093f\u092f\u0917\u091c\u0948\u0941\u092c\u091a\u0913\u0906"
    "\u094b\u0908\u0921\u0916\u0909\u093c\u0910\u0905\u090f\u0936\u0935\u0939"
    "\u0925\u0942\u091f\u090a\u091b\u0901\u092b\u094c\u0907\u092d\u0927\u0920"
    "-\u091d\u0922\u0937\u0923\u0914\u0918\u091e\u0943\u0903'\u0949\u200d"
)

_URDU_EDGE_VOICES: Tuple[str, ...] = (
    "ur-IN-GulNeural",
    "ur-IN-SalmanNeural",
    "ur-PK-UzmaNeural",
    "ur-PK-AsadNeural",
)
_KASHMIRI_MATCHA_VOICES: Tuple[str, ...] = ("Female", "Male")

_KASHMIRI_CHAR_NORMALIZATION = str.maketrans(
    {
        "ي": "ی",
        "ك": "ک",
        "\u0672": "\u0627\u0654",  # ٲ -> أ (Matcha Kashmiri symbols support Alef + Hamza Above)
        "\u0673": "\u0627",        # ٳ -> ا
        "\u06C6": "\u0648",        # ۆ -> و
        "\u06CF": "\u0648",        # ۏ -> و
        "۔": " ",
    }
)

_DOGRI_UNITS: Tuple[str, ...] = (
    "सिफर", "इक", "दो", "तिन्न", "चार", "पंज", "छे", "सत्त", "अठ", "नौ",
    "दस", "ग्यारह", "बारह", "तेरह", "चौदह", "पंद्रह", "सोलह", "सत्रह", "अठारह", "उन्नीस",
    "बीह", "इक्कीस", "बाईस", "तेईस", "चौबीस", "पच्चीस", "छब्बीस", "सत्ताईस", "अट्ठाईस", "उनतीस",
    "तीस", "इकतीस", "बत्तीस", "तैंतीस", "चौंतीस", "पैंतीस", "छत्तीस", "सैंतीस", "अड़तीस", "उनतालीस",
    "चालीस", "इकतालीस", "बयालीस", "तैंतालीस", "चवालीस", "पैंतालीस", "छियालीस", "सैंतालीस", "अड़तालीस", "उनचास",
    "पचास", "इक्यावन", "बावन", "तिरेपन", "चौवन", "पचपन", "छप्पन", "सत्तावन", "अट्ठावन", "उनसठ",
    "साठ", "इकसठ", "बासठ", "तिरेसठ", "चौंसठ", "पैंसठ", "छियासठ", "सड़सठ", "अड़सठ", "उनहत्तर",
    "सत्तर", "इकहत्तर", "बहत्तर", "तिहत्तर", "चौहत्तर", "पचहत्तर", "छिहत्तर", "सतहत्तर", "अठहत्तर", "उनासी",
    "अस्सी", "इक्यासी", "बयासी", "तिरासी", "चौरासी", "पचासी", "छियासी", "सतासी", "अठासी", "नवासी",
    "नब्बे", "इक्यानवे", "बानवे", "तिरानवे", "चौरानवे", "पचानवे", "छियानवे", "सतानवे", "अठानवे", "निन्यानवे",
)

_DEVANAGARI_DIGITS_MAP = str.maketrans("०१२३४५६७८९", "0123456789")

_DOMAIN_LATIN_TO_DEVANAGARI: Dict[str, str] = {
    "hunarlink": "हुनरलिंक",
    "hunarsathi": "हुनरसाथी",
    "pashmina": "पश्मीना",
    "khudrang": "खुदरंग",
    "kani": "कानी",
    "sozni": "सोज़नी",
    "jamawar": "जामावार",
    "kashmir": "कश्मीर",
    "kashmiri": "कश्मीरी",
    "koshur": "कोशुर",
    "jammu": "जम्मू",
    "srinagar": "श्रीनगर",
    "anantnag": "अनंतनाग",
    "pampore": "पम्पोर",
    "budgam": "बडगाम",
    "baramulla": "बारामुला",
    "basohli": "बसोहली",
    "kishtwar": "किश्तवाड़",
    "kanihama": "कनिहामा",
    "changthangi": "चांगथांगी",
    "dogri": "डोगरी",
    "urdu": "उर्दू",
    "punjabi": "पंजाबी",
    "ladakh": "लद्दाख",
    "walnut": "अखरोट",
    "wood": "लकड़ी",
    "woodcarving": "लकड़ी नक्काशी",
    "papier": "पेपियर",
    "mache": "माशे",
    "tag": "टैग",
    "tags": "टैग्स",
    "seal": "सील",
    "laser": "लेज़र",
    "qr": "क्यू आर",
    "tagged": "टैग्ड",
    "code": "कोड",
    "codes": "कोड्स",
    "gi": "जी आई",
    "jk": "जे के",
    "hl": "एच एल",
    "ord": "आर्डर",
    "order": "आर्डर",
    "orders": "आर्डर्स",
    "escrow": "एस्क्रो",
    "wholesale": "होलसेल",
    "moq": "एम ओ क्यू",
    "shawl": "शाल",
    "shawls": "शाल",
    "stole": "स्टोल",
    "stoles": "स्टोल",
    "silk": "सिल्क",
    "rug": "रग",
    "rugs": "रग्स",
    "carpet": "कालीन",
    "carpets": "कालीन",
    "cashmere": "कश्मीरी ऊन",
    "wool": "ऊन",
    "craft": "क्राफ्ट",
    "crafts": "क्राफ्ट्स",
    "craftsmanship": "कारीगरी",
    "artisan": "कारीगर",
    "artisans": "कारीगरों",
    "guild": "गिल्ड",
    "embroidery": "कढ़ाई",
    "handloom": "हथकरघा",
    "handmade": "हाथ दा बन्या",
    "authentic": "असली",
    "authenticity": "असलीयत",
    "verify": "जांच",
    "verified": "सत्यापित",
    "certification": "प्रमाणन",
    "certified": "प्रमाणित",
    "guarantee": "गारंटी",
    "refund": "वापसी",
    "quality": "क्वालिटी",
    "product": "प्रोडक्ट",
    "products": "प्रोडक्ट्स",
    "item": "आइटम",
    "items": "आइटम्स",
    "category": "कैटेगरी",
    "price": "कीमत",
    "prices": "कीमतां",
    "quote": "कोट",
    "quotes": "कोट्स",
    "tier": "टीयर",
    "bulk": "थोक",
    "stock": "स्टॉक",
    "available": "उपलब्ध",
    "buyer": "खरीददार",
    "seller": "विक्रेता",
    "dealer": "डीलर",
    "admin": "एडमिन",
    "guest": "मेहमान",
    "account": "खाता",
    "status": "स्थिति",
    "confirmed": "कन्फर्म",
    "confirm": "कन्फर्म",
    "packed": "पैक",
    "loom": "करघा",
    "delivered": "डिलीवर",
    "delivery": "डिलीवरी",
    "shipped": "रवाना",
    "tracking": "ट्रैकिंग",
    "track": "ट्रैक",
    "cancel": "रद्द",
    "cancelled": "रद्द",
    "summary": "सारांश",
    "revenue": "कमाई",
    "sales": "बिक्री",
    "top": "टॉप",
    "rating": "रेटिंग",
    "review": "समीक्षा",
    "upi": "यू पी आई",
    "cod": "सी ओ डी",
    "card": "कार्ड",
    "gst": "जी एस टी",
    "rs": "रुपए",
    "inr": "रुपए",
    "micron": "माइक्रोन",
    "microns": "माइक्रोन",
    "piece": "पीस",
    "pieces": "पीस",
    "pcs": "पीस",
    "unit": "यूनिट",
    "units": "यूनिट",
    "kg": "किलो",
    "gram": "ग्राम",
    "grams": "ग्राम",
    "percent": "प्रतिशत",
    "hello": "नमस्ते",
    "hi": "नमस्ते",
    "welcome": "स्वागत",
    "sorry": "माफ करना",
    "please": "किरपा करियै",
    "thanks": "धन्यवाद",
    "thank": "धन्यवाद",
    "yes": "हां जी",
    "no": "नहीं",
    "ok": "ठीक ऐ",
    "okay": "ठीक ऐ",
}

_LETTER_TO_DEVANAGARI: Dict[str, str] = {
    "a": "ए", "b": "बी", "c": "सी", "d": "डी", "e": "ई", "f": "एफ", "g": "जी",
    "h": "एच", "i": "आई", "j": "जे", "k": "के", "l": "एल", "m": "एम", "n": "एन",
    "o": "ओ", "p": "पी", "q": "क्यू", "r": "आर", "s": "एस", "t": "टी", "u": "यू",
    "v": "वी", "w": "डब्ल्यू", "x": "एक्स", "y": "वाई", "z": "ज़ेड",
}

_LATIN_DIGRAPHS: Tuple[Tuple[str, str], ...] = (
    ("tion", "शन"), ("sion", "शन"), ("sh", "श"), ("ch", "च"), ("th", "थ"),
    ("ph", "फ"), ("ee", "ई"), ("oo", "ऊ"), ("ou", "आउ"), ("ow", "ओ"),
    ("ai", "ए"), ("ay", "ए"), ("ea", "ई"), ("ck", "क"), ("qu", "क्व"),
    ("ng", "ंग"),
)
_LATIN_PHONEMES: Dict[str, str] = {
    "a": "अ", "b": "ब", "c": "क", "d": "ड", "e": "ए", "f": "फ", "g": "ग",
    "h": "ह", "i": "इ", "j": "ज", "k": "क", "l": "ल", "m": "म", "n": "न",
    "o": "ओ", "p": "प", "q": "क", "r": "र", "s": "स", "t": "ट", "u": "उ",
    "v": "व", "w": "व", "x": "क्स", "y": "य", "z": "ज़",
}

_CURRENCY_RE = re.compile(r"(?:₹|rs\.?|inr)\s*([0-9०-९][0-9०-९,]*(?:\.[0-9०-९]+)?)", re.IGNORECASE)
_PERCENT_RE = re.compile(r"\b([0-9०-९]+(?:\.[0-9०-९]+)?)\s*%")
_CODE_TOKEN_RE = re.compile(r"\b[A-Za-z]{2,}(?:-[A-Za-z0-9]+){1,}\b")
_DECIMAL_RE = re.compile(r"\b([0-9०-९]+)\.([0-9०-९]+)\b")
_INT_TOKEN_RE = re.compile(r"\b[0-9०-९][0-9०-९,]*\b")
_LATIN_WORD_RE = re.compile(r"\b[a-zA-Z]+\b")


def _transliterate_latin_word(word: str) -> str:
    """Pronounce unknown Latin words syllable-by-syllable instead of letter-by-letter spelling."""
    low = word.lower()
    if low in _DOMAIN_LATIN_TO_DEVANAGARI:
        return _DOMAIN_LATIN_TO_DEVANAGARI[low]
    if len(word) <= 3 and word.isupper():
        return " ".join(_LETTER_TO_DEVANAGARI.get(ch, "") for ch in low)
    if len(word) == 1:
        return _LETTER_TO_DEVANAGARI.get(low, "")
    out: List[str] = []
    idx = 0
    while idx < len(low):
        matched = False
        for grapheme, dev in _LATIN_DIGRAPHS:
            if low.startswith(grapheme, idx):
                out.append(dev)
                idx += len(grapheme)
                matched = True
                break
        if not matched:
            ch = low[idx]
            if idx == len(low) - 1 and ch == "e" and len(low) > 2:
                idx += 1
                continue
            out.append(_LATIN_PHONEMES.get(ch, ""))
            idx += 1
    return "".join(out)


def _int_to_dogri_words(num: int) -> str:
    """Convert non-negative integer into natural spoken Dogri/Hindi Indian-scale Devanagari words."""
    if num < 0:
        return "माइनस " + _int_to_dogri_words(-num)
    if num < 100:
        return _DOGRI_UNITS[num]

    parts: List[str] = []
    crore, rem = divmod(num, 10_000_000)
    if crore:
        parts.append(f"{_int_to_dogri_words(crore)} करोड़")
    lakh, rem = divmod(rem, 100_000)
    if lakh:
        parts.append(f"{_int_to_dogri_words(lakh)} लाख")
    thousand, rem = divmod(rem, 1_000)
    if thousand:
        parts.append(f"{_int_to_dogri_words(thousand)} हज़ार")
    hundred, rem = divmod(rem, 100)
    if hundred:
        parts.append(f"{_DOGRI_UNITS[hundred]} सौ")
    if rem:
        parts.append(_DOGRI_UNITS[rem])
    return " ".join(parts)


def _spell_digits(digits: str) -> str:
    normalized = digits.translate(_DEVANAGARI_DIGITS_MAP)
    return " ".join(_DOGRI_UNITS[int(ch)] for ch in normalized if ch.isdigit())


def normalize_dogri_tts_text(text: str) -> str:
    """Normalize currency, numbers, GI/order codes, and domain terms into Dogri MMS Devanagari tokens."""
    if not text:
        return ""

    out = text.strip().translate(_DEVANAGARI_DIGITS_MAP).replace("\u0911", "\u0906\u0949")

    # Drop redundant parenthesized English repeats like "लेज़र किउ-आर (Laser QR)" or "जी.आई. (GI)"
    if re.search(r"[\u0900-\u097F]", out):
        out = re.sub(r"\s*\(\s*[A-Za-z][A-Za-z0-9\s\-/]{0,36}\)", "", out)

    # Collapse dotted acronyms like जी.आई. -> जी आई before punctuation -> pause replacement
    out = re.sub(r"\.(?=[^\W\d_]{1,3}(?:\.|[\s,!?।॥]|$))", " ", out)
    out = re.sub(r"(?<=[^\W\d_])\.(?=[\s,!?।॥]|$)", " ", out)

    # Expand currency amounts like ₹36,000 -> छत्तीस हज़ार रुपए
    def _replace_currency(m: re.Match[str]) -> str:
        raw_num = m.group(1).replace(",", "")
        if "." in raw_num:
            whole_s, frac_s = raw_num.split(".", 1)
            whole_w = _int_to_dogri_words(int(whole_s or "0"))
            frac_w = _spell_digits(frac_s)
            return f" {whole_w} दशमलव {frac_w} रुपए "
        return f" {_int_to_dogri_words(int(raw_num))} रुपए "

    out = _CURRENCY_RE.sub(_replace_currency, out)

    def _replace_percent(m: re.Match[str]) -> str:
        raw_num = m.group(1)
        if "." in raw_num:
            whole_s, frac_s = raw_num.split(".", 1)
            return f"{_int_to_dogri_words(int(whole_s or '0'))} दशमलव {_spell_digits(frac_s)} प्रतिशत"
        return f"{_int_to_dogri_words(int(raw_num))} प्रतिशत"

    out = _PERCENT_RE.sub(_replace_percent, out)

    # Expand compound codes like GI-JK-PASH-8821 or GI-tag segment by segment
    def _replace_code(m: re.Match[str]) -> str:
        segs: List[str] = []
        for seg in m.group(0).split("-"):
            low = seg.lower()
            if low in _DOMAIN_LATIN_TO_DEVANAGARI:
                segs.append(_DOMAIN_LATIN_TO_DEVANAGARI[low])
            elif seg.isdigit():
                segs.append(_spell_digits(seg))
            else:
                segs.append(_transliterate_latin_word(seg))
        return " ".join(s for s in segs if s)

    out = _CODE_TOKEN_RE.sub(_replace_code, out)

    # Expand decimals like 14.2 -> चौदह दशमलव दो
    def _replace_decimal(m: re.Match[str]) -> str:
        whole_w = _int_to_dogri_words(int(m.group(1)))
        frac_w = _spell_digits(m.group(2))
        return f"{whole_w} दशमलव {frac_w}"

    out = _DECIMAL_RE.sub(_replace_decimal, out)

    # Expand remaining integers cleanly
    def _replace_int(m: re.Match[str]) -> str:
        cleaned_num = m.group(0).replace(",", "")
        if len(cleaned_num) > 9:
            return _spell_digits(cleaned_num)
        return _int_to_dogri_words(int(cleaned_num))

    out = _INT_TOKEN_RE.sub(_replace_int, out)

    # Replace domain/English terms using lexicon or compact phonetic mapping
    out = _LATIN_WORD_RE.sub(lambda m: _transliterate_latin_word(m.group(0)), out)

    # Decompose precomposed nukta Devanagari chars (ड़ -> ड+़, ज़ -> ज+़, फ़ -> फ+़) so tokens.txt keeps them!
    out = unicodedata.normalize("NFD", out).replace("ङ", "ंग")

    # Map punctuation into MMS pause tokens and filter cleanly to tokens.txt vocabulary
    out = re.sub(r"[।॥.!?,;:()\[\]{}\"“”/]+", " - ", out)
    filtered = "".join(ch if ch in _DGO_ALLOWED_CHARS else " " for ch in out)
    filtered = re.sub(r"(?:\s*-\s*){2,}", " - ", filtered)
    filtered = re.sub(r"\s{2,}", " ", filtered).strip(" -")
    return filtered


def normalize_kashmiri_tts_text(text: str) -> str:
    """Normalize Kashmiri currency, symbols, and Perso-Arabic letters for Matcha-TTS-Kashmiri."""
    if not text:
        return ""
    out = text.strip().translate(_DEVANAGARI_DIGITS_MAP)
    out = _CURRENCY_RE.sub(lambda m: f" {m.group(1).replace(',', '')} رۄپیہِ ", out)
    out = out.translate(_KASHMIRI_CHAR_NORMALIZATION)
    out = re.sub(r"[#*_`~|]+", " ", out)
    out = re.sub(r"([A-Za-z0-9]+)-([A-Za-z0-9]+)", r"\1 \2", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out


class RegionalTTSProvider:
    """Server-side regional TTS routing for Urdu (`edge-tts`), Dogri (`sherpa-onnx`), and Kashmiri (`matcha`)."""

    def __init__(self, settings: Optional[VoiceSettings] = None) -> None:
        self._settings = settings or get_voice_settings()
        self._dgo_tts: Any = None
        self._dgo_lock = threading.Lock()

    def _dgo_model_paths(self) -> Tuple[Path, Path]:
        base = self._settings.resolve_regional_models_dir() / self._settings.dogri_tts_model_name
        return (
            base / self._settings.dogri_tts_model_file,
            base / self._settings.dogri_tts_tokens_file,
        )

    @staticmethod
    def _has_package(name: str) -> bool:
        return importlib.util.find_spec(name) is not None

    def is_available(self, language_code: str) -> bool:
        """Return True when installed runtime packages/endpoints support `language_code`."""
        if not self._settings.enable_regional_tts_fallback:
            return False
        if language_code == "ur-IN":
            return self._has_package("edge_tts")
        if language_code == "doi-IN":
            if not self._has_package("sherpa_onnx"):
                return False
            model_path, tokens_path = self._dgo_model_paths()
            return model_path.is_file() and tokens_path.is_file()
        if language_code == "ks-IN":
            return bool(
                self._settings.kashmiri_tts_enabled
                and self._settings.kashmiri_tts_space_url.strip()
                and self._has_package("httpx")
            )
        return False

    def available_languages(self) -> List[str]:
        """Return regional language codes currently ready for gateway TTS playback."""
        langs: List[str] = []
        for code in ("ks-IN", "ur-IN", "doi-IN"):
            if self.is_available(code):
                langs.append(code)
        return langs

    def describe_language(self, language_code: str) -> Optional[Dict[str, Any]]:
        if not self.is_available(language_code):
            return None
        if language_code == "ur-IN":
            urdu_speakers = list(dict.fromkeys([self._settings.edge_tts_urdu_voice, *_URDU_EDGE_VOICES]))
            return {
                "engine": "edge_tts",
                "model_name": self._settings.edge_tts_urdu_voice,
                "default_speaker": self._settings.edge_tts_urdu_voice,
                "speakers": urdu_speakers,
                "audio_format": "mp3",
                "sample_rate": 24000,
            }
        if language_code == "doi-IN":
            return {
                "engine": "mms_onnx",
                "model_name": self._settings.dogri_tts_model_name,
                "default_speaker": self._settings.dogri_tts_voice_name,
                "speakers": [self._settings.dogri_tts_voice_name],
                "audio_format": "linear16",
                "sample_rate": 16000,
            }
        if language_code == "ks-IN":
            return {
                "engine": "matcha_kashmiri",
                "model_name": self._settings.kashmiri_tts_model_name,
                "default_speaker": self._settings.kashmiri_tts_default_voice,
                "speakers": list(_KASHMIRI_MATCHA_VOICES),
                "audio_format": "linear16",
                "sample_rate": 22050,
            }
        return None

    def _get_dogri_engine(self) -> Any:
        with self._dgo_lock:
            if self._dgo_tts is not None:
                return self._dgo_tts

            model_path, tokens_path = self._dgo_model_paths()
            cache_key = (
                str(model_path.resolve()),
                str(tokens_path.resolve()),
                int(self._settings.dogri_tts_num_threads),
            )
            with _DOGRI_ENGINE_CACHE_LOCK:
                cached = _DOGRI_ENGINE_CACHE.get(cache_key)
                if cached is not None:
                    self._dgo_tts = cached
                    return cached

            import sherpa_onnx

            cfg = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                        model=str(model_path),
                        tokens=str(tokens_path),
                    ),
                    num_threads=self._settings.dogri_tts_num_threads,
                ),
                max_num_sentences=1,
            )
            engine = sherpa_onnx.OfflineTts(cfg)
            with _DOGRI_ENGINE_CACHE_LOCK:
                _DOGRI_ENGINE_CACHE[cache_key] = engine
            self._dgo_tts = engine
            return self._dgo_tts

    async def warmup(self) -> Dict[str, Any]:
        """Pre-load local Dogri ONNX engine off the event loop so first spoken turn has 0 cold-load lag."""
        warmed: Dict[str, Any] = {"available": self.available_languages()}
        if self.is_available("doi-IN"):
            tts = await asyncio.to_thread(self._get_dogri_engine)
            warmed["doi-IN"] = {"ready": True, "sample_rate": int(getattr(tts, "sample_rate", 16000) or 16000)}
        return warmed

    def _synthesize_dogri_pcm_sync(self, text: str) -> Tuple[int, bytes]:
        tts = self._get_dogri_engine()
        normalized = normalize_dogri_tts_text(text)
        if not normalized:
            return int(tts.sample_rate), b""
        audio = tts.generate(normalized, sid=0, speed=self._settings.dogri_tts_speed)
        pcm_int16 = array(
            "h",
            (max(-32768, min(32767, int(round(s * 32767.0)))) for s in audio.samples),
        )
        return int(audio.sample_rate or tts.sample_rate), pcm_int16.tobytes()

    async def _synthesize_kashmiri_wav_bytes(
        self,
        text: str,
        *,
        speaker: Optional[str] = None,
    ) -> bytes:
        import httpx

        normalized = normalize_kashmiri_tts_text(text)
        if not normalized:
            return b""

        voice_key = (speaker or "").strip().lower()
        voice = (
            "Male"
            if voice_key == "male"
            else ("Female" if voice_key == "female" else self._settings.kashmiri_tts_default_voice)
        )
        base_url = self._settings.kashmiri_tts_space_url.rstrip("/")
        call_url = f"{base_url}/gradio_api/call/pipeline"
        timeout = httpx.Timeout(self._settings.kashmiri_tts_timeout_sec, connect=10.0)

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            post_resp = await client.post(
                call_url,
                json={"data": [normalized, False, voice, self._settings.kashmiri_tts_quality]},
            )
            post_resp.raise_for_status()
            event_id = (post_resp.json() or {}).get("event_id")
            if not event_id:
                raise RuntimeError("Matcha Kashmiri Space did not return a Gradio event_id.")

            audio_url: Optional[str] = None
            sse_url = f"{call_url}/{event_id}"
            async with client.stream("GET", sse_url) as sse_resp:
                sse_resp.raise_for_status()
                current_event = ""
                async for line in sse_resp.aiter_lines():
                    if line.startswith("event:"):
                        current_event = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        raw_data = line.split(":", 1)[1].strip()
                        if current_event == "error":
                            raise RuntimeError(f"Matcha Kashmiri Space error: {raw_data}")
                        if current_event == "complete":
                            parsed = json.loads(raw_data)
                            if isinstance(parsed, list) and len(parsed) >= 2 and isinstance(parsed[1], dict):
                                file_meta = parsed[1]
                                audio_url = file_meta.get("url")
                                if not audio_url and file_meta.get("path"):
                                    audio_url = f"{base_url}/gradio_api/file={file_meta['path']}"
                            break

            if not audio_url:
                raise RuntimeError("Matcha Kashmiri Space completed without an audio URL.")

            wav_resp = await client.get(audio_url)
            wav_resp.raise_for_status()
            return bytes(wav_resp.content)

    async def synthesize_stream(
        self,
        text: str,
        *,
        language_code: str,
        speaker: Optional[str] = None,
        prefer_wav_for_pcm: bool = False,
    ) -> Tuple[TTSAudioFormat, int, str, AsyncIterator[bytes]]:
        """Stream synthesized audio chunks for regional gateway languages (`ur-IN`, `doi-IN`, `ks-IN`)."""
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Regional TTS input text cannot be empty.")

        if language_code == "ur-IN" and self.is_available("ur-IN"):
            import edge_tts

            allowed_urdu_voices = {self._settings.edge_tts_urdu_voice, *_URDU_EDGE_VOICES}
            voice = (
                speaker
                if speaker and speaker in allowed_urdu_voices
                else self._settings.edge_tts_urdu_voice
            )

            async def _edge_iter() -> AsyncIterator[bytes]:
                comm = edge_tts.Communicate(cleaned, voice=voice)
                async for item in comm.stream():
                    if item.get("type") == "audio" and item.get("data"):
                        yield bytes(item["data"])

            return TTSAudioFormat.MP3, 24000, voice, _edge_iter()

        if language_code == "doi-IN" and self.is_available("doi-IN"):
            sentences = _split_tts_sentences(cleaned, max_chars=85)
            tts = await asyncio.to_thread(self._get_dogri_engine)
            engine_sr = int(getattr(tts, "sample_rate", 16000) or 16000)
            dgo_voice = self._settings.dogri_tts_voice_name

            if prefer_wav_for_pcm:
                pcm_parts: List[bytes] = []
                out_sr = engine_sr
                for sentence in sentences:
                    seg_sr, seg_pcm = await asyncio.to_thread(self._synthesize_dogri_pcm_sync, sentence)
                    if seg_pcm:
                        out_sr = seg_sr
                        pcm_parts.append(seg_pcm)
                joined = b"".join(pcm_parts)
                wav_payload = _pcm16_to_wav_bytes(joined, sample_rate=out_sr) if joined else b""

                async def _dgo_wav_iter() -> AsyncIterator[bytes]:
                    for off in range(0, len(wav_payload), 16384):
                        yield wav_payload[off : off + 16384]

                return TTSAudioFormat.WAV, out_sr, dgo_voice, _dgo_wav_iter()

            async def _dgo_pcm_iter() -> AsyncIterator[bytes]:
                for sentence in sentences:
                    _sr, seg_pcm = await asyncio.to_thread(self._synthesize_dogri_pcm_sync, sentence)
                    for piece in _iter_aligned_pcm_slices(seg_pcm):
                        yield piece

            return TTSAudioFormat.LINEAR16, engine_sr, dgo_voice, _dgo_pcm_iter()

        if language_code == "ks-IN" and self.is_available("ks-IN"):
            sentences = _split_tts_sentences(cleaned, max_chars=160)
            voice_key = (speaker or "").strip().lower()
            resolved_voice = (
                "Male"
                if voice_key == "male"
                else ("Female" if voice_key == "female" else self._settings.kashmiri_tts_default_voice)
            )

            if prefer_wav_for_pcm:
                pcm_parts: List[bytes] = []
                out_sr = 22050
                for sentence in sentences:
                    wav_bytes = await self._synthesize_kashmiri_wav_bytes(sentence, speaker=resolved_voice)
                    if wav_bytes:
                        out_sr, seg_pcm = _wav_bytes_to_pcm16(wav_bytes)
                        if seg_pcm:
                            pcm_parts.append(seg_pcm)
                joined = b"".join(pcm_parts)
                wav_payload = _pcm16_to_wav_bytes(joined, sample_rate=out_sr) if joined else b""

                async def _ks_wav_iter() -> AsyncIterator[bytes]:
                    for off in range(0, len(wav_payload), 16384):
                        yield wav_payload[off : off + 16384]

                return TTSAudioFormat.WAV, out_sr, f"matcha-ks-{resolved_voice.lower()}", _ks_wav_iter()

            async def _ks_pcm_iter() -> AsyncIterator[bytes]:
                for sentence in sentences:
                    wav_bytes = await self._synthesize_kashmiri_wav_bytes(sentence, speaker=resolved_voice)
                    if not wav_bytes:
                        continue
                    _sr, seg_pcm = _wav_bytes_to_pcm16(wav_bytes)
                    for piece in _iter_aligned_pcm_slices(seg_pcm):
                        yield piece

            return TTSAudioFormat.LINEAR16, 22050, f"matcha-ks-{resolved_voice.lower()}", _ks_pcm_iter()

        raise ValueError(f"Regional gateway TTS is unavailable for '{language_code}'.")
