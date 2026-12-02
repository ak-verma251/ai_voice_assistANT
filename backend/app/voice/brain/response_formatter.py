"""Speech-friendly formatting and progressive sentence chunking for TTS playback."""

from __future__ import annotations

import re
from typing import Dict, List

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+", re.MULTILINE)
_MD_BOLD_ITALIC_RE = re.compile(r"(\*\*|__|\*|_|`{1,3})")
_URL_RE = re.compile(r"https?://\S+")
_PIPE_RE = re.compile(r"\s*\|\s*")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_MULTI_NEWLINE_RE = re.compile(r"\n{2,}")

# Direct internal stack/config/vendor tokens that the voice assistant must never disclose or discuss.
_INTERNAL_TECH_STACK_RE = re.compile(
    r"(?:"
    r"\b(?:gemini|sarvam|saaras|bulbul|matcha(?:-tts)?|mms-dgo|mms-tts|edge-tts|"
    r"onnx(?:runtime)?|pytorch|fastapi|uvicorn|pydantic|starlette|websockets?|"
    r"audioworklet|hlva|groq|openai|chatgpt|claude|anthropic|langchain|"
    r"gemini_api_key|sarvam_api_key|jwt_secret_key|"
    r"search_products|find_products_by_category|find_products_by_price_range|"
    r"get_product_details|compare_products|find_artisan_products_by_region|"
    r"check_order_status|track_shipment|get_seller_profile|get_seller_listings|"
    r"get_seller_sales_stats|get_seller_order_stats|get_seller_inventory|"
    r"explain_listing_procedures|get_seller_verification_status|"
    r"search_wholesale_products|get_bulk_product_info|"
    r"collect_wholesale_requirements|create_wholesale_enquiry|"
    r"explain_policies|get_user_profile)\b"
    r"|(?<![A-Za-z0-9_])\.env\b"
    r"|\b(?:large\s+language\s+model|llm|system\s+prompt|developer\s+prompt|"
    r"system\s+instruction|speech[- ]to[- ]text\s+(?:model|engine|api)|"
    r"text[- ]to[- ]speech\s+(?:model|engine|api)|(?:stt|tts)\s+(?:model|engine|pipeline)|"
    r"rest\s+api|api\s+keys?|tech\s+stack|source\s+code|codebase|training\s+data)\b"
    r"|\b(?:trained|built|developed|created)\s+by\s+google\b"
    r"|\bgoogle\s+(?:ai|genai|deepmind)\b"
    r")",
    re.IGNORECASE,
)

# Self-referential questions probing how the voice assistant works internally or asking for its technical info.
_SELF_TECHNICAL_QUERY_RE = re.compile(
    r"(?:"
    r"\b(?:technical\s+(?:info(?:rmation)?|details?|specs?|specifications?|architecture|stack|setup)\s+"
    r"(?:of|about|for)\s+(?:(?:the\s+|this\s+|our\s+|your\s+)?(?:voice\s+)?(?:assistant|bot|chatbot|hunarsathi|ai|system)|you|yourself))\b"
    r"|\b(?:your|our\s+assistant(?:'s)?|the\s+assistant(?:'s)?|this\s+assistant(?:'s)?|hunarsathi(?:'s)?)\s+"
    r"(?:technical\s+(?:info(?:rmation)?|details?|specs?|architecture|stack)|ai\s+model|model|llm|"
    r"tts|stt|voice\s+(?:model|engine)|speech\s+(?:model|engine)|backend|server|architecture|"
    r"apis?|code|source\s+code|prompts?|instructions?|tools?|database|pipeline|config(?:uration)?)\b"
    r"|\b(?:which|what|name\s+the)\s+(?:ai\s+|llm\s+|tts\s+|stt\s+|voice\s+)?model\s+"
    r"(?:are\s+you|do\s+you|is\s+(?:this|the)\s+assistant|does\s+hunarsathi)\b"
    r"|\b(?:which|what)\s+(?:ai|llm|stt|tts|voice\s+engine|backend|framework|server|database|programming\s+language)\b"
    r"|\bhow\s+(?:are|were|do|is)\s+(?:you|this\s+(?:voice\s+)?assistant|the\s+assistant|hunarsathi|the\s+bot)\s+"
    r"(?:built|made|coded|programmed|trained|created|designed|powered|architected|implemented)\b"
    r"|\bwho\s+(?:built|made|trained|created|coded|developed)\s+"
    r"(?:you|this\s+(?:voice\s+)?assistant|the\s+assistant|hunarsathi)\b"
    r"|(?:असिस्टैंट|असिस्टेंट|तुहाड़ी|तुहाड़ा|तुसां\s+दी|तुसां\s+दा|तुम्हारी|तुम्हारा|आपकी|आपका|अपनी|اسسٹنٹ|آپ\s+کا|آپ\s+کی|تُہنٛد|ਅਸਿਸਟੈਂਟ|ਤੁਹਾਡਾ|ਤੁਹਾਡੀ).{0,30}"
    r"(?:तकनीकी\s*(?:जानकारी|विवरण|डिटेल्स?)|टیکنیکل|تکنیقی|ਤਕਨੀਕੀ|एआई\s*मॉडल|मॉडल|ماڈل|ਮਾਡل|बैकएंड|सर्वर|प्रॉम्प्ट|پرامپٹ|एपीआई|कोड)"
    r"|(?:तुस|तुसां|तुम|आप|تُہؠ|آپ|ਤੁਸੀਂ).{0,25}(?:केह्ड़ा|कौन\s*सा|کُس|کون\s*سا|ਕਿਹੜਾ)\s*(?:एआई|मॉडल|ماڈل|ਮਾਡل|वॉइस\s*इंजन)"
    r")",
    re.IGNORECASE,
)

_TECHNICAL_REFUSAL_MESSAGES: Dict[str, str] = {
    "en-IN": (
        "I cannot share internal technical details about this voice assistant. "
        "I'm HunarSathi, and I'd be glad to help you explore authentic handicrafts from Jammu and Kashmir, "
        "verify GI tags, or check your orders."
    ),
    "hi-IN": (
        "मैं इस वॉइस असिस्टेंट की आंतरिक तकनीकी जानकारी साझा नहीं कर सकती। "
        "मैं हुनरसाथी हूँ और जम्मू और कश्मीर के प्रामाणिक हस्तशिल्प, जीआई प्रमाणन या ऑर्डर में आपकी मदद कर सकती हूँ।"
    ),
    "pa-IN": (
        "ਮੈਂ ਇਸ ਵੌਇਸ ਅਸਿਸਟੈਂਟ ਦੀ ਅੰਦਰੂਨੀ ਤਕਨੀਕੀ ਜਾਣਕਾਰੀ ਸਾਂਝੀ ਨਹੀਂ ਕਰ ਸਕਦੀ। "
        "ਮੈਂ ਹੁਨਰਸਾਥੀ ਹਾਂ ਅਤੇ ਜੰਮੂ ਅਤੇ ਕਸ਼ਮੀਰ ਦੇ ਪ੍ਰਮਾਣਿਤ ਦਸਤਕਾਰੀ ਉਤਪਾਦਾਂ, ਜੀਆਈ ਸਰਟੀਫਿਕੇਟ ਜਾਂ ਆਰਡਰਾਂ ਵਿੱਚ ਤੁਹਾਡੀ ਮਦਦ ਕਰ ਸਕਦੀ ਹਾਂ।"
    ),
    "ur-IN": (
        "میں اس وائس اسسٹنٹ کی اندرونی تکنیکی تفصیلات شیئر نہیں کر سکتی۔ "
        "میں ہنرساتھی ہوں اور جموں و کشمیر کے مستند دستکاری مصنوعات، جی آئی سرٹیفکیٹ یا آرڈرز میں آپ کی مدد کر سکتی ہوں۔"
    ),
    "doi-IN": (
        "मैं अपनी तकनीकी जानकारी नी दस्सी सकदी। "
        "तुस मिगी जम्मू ते कश्मीर दे असली दस्तकारी सामान, जी आई टैग जां ऑर्डर बारै पुच्छी सकदे ओ।"
    ),
    "ks-IN": (
        "بہٕ ہٮ۪کہٕ نہٕ امہِ وائس اسسٹنٹٕچ اندرونی تکنیکی جانکٲری دِتھ۔ "
        "تُہؠ ہٮ۪کِو مےٚ جۆم تہٕ کٔشیٖرِ ہٕنٛدؠ اصلی دٔستکٲری چیٖز یا آرڈر بارَس منٛز پٔژھِتھ۔"
    ),
}

# Sentence boundary regex: punctuation followed by whitespace, avoiding decimal dots (e.g. 13.8).
# Supports Latin (.!?), Devanagari/Gurmukhi danda (।॥), Urdu/Kashmiri full stop (۔), and Arabic/Urdu/Kashmiri question mark (؟).
_SENTENCE_BOUNDARY_RE = re.compile(
    r"(?<!\d)(?<!Rs)(?<!Dr)(?<!Mr)(?<!Mrs)(?<!St)([.!?।॥۔؟])\s+"
)


class ResponseFormatter:
    """Formats assistant text for visual transcript display, clean TTS, and safety guardrails."""

    @staticmethod
    def is_assistant_technical_query(text: str) -> bool:
        """Return True when the user asks about internal models, APIs, prompts, or assistant tech details."""
        cleaned = (text or "").strip()
        if not cleaned:
            return False
        return bool(_INTERNAL_TECH_STACK_RE.search(cleaned) or _SELF_TECHNICAL_QUERY_RE.search(cleaned))

    @staticmethod
    def contains_technical_leak(text: str) -> bool:
        """Return True when generated text exposes internal models, providers, tools, or stack internals."""
        cleaned = (text or "").strip()
        if not cleaned:
            return False
        return bool(_INTERNAL_TECH_STACK_RE.search(cleaned))

    @staticmethod
    def get_technical_refusal_message(language_code: str) -> str:
        """Return polite localized refusal redirecting to Jammu and Kashmir HunarLink commerce."""
        return _TECHNICAL_REFUSAL_MESSAGES.get(language_code, _TECHNICAL_REFUSAL_MESSAGES["en-IN"])

    @staticmethod
    def format_for_display(text: str) -> str:
        """Clean extraneous whitespace while preserving readable display text."""
        cleaned = (text or "").strip()
        cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned)
        return cleaned

    @staticmethod
    def format_for_speech(text: str) -> str:
        """Convert LLM markdown output into clean natural prose safe for TTS pronunciation.

        Preserves exact prices (₹), GI IDs, order IDs, quantities, dates, and proper nouns.
        """
        if not text:
            return ""

        out = text.strip()
        out = _MD_LINK_RE.sub(r"\1", out)
        out = _URL_RE.sub("", out)
        out = _MD_HEADING_RE.sub("", out)
        out = _MD_BULLET_RE.sub("", out)
        out = _MD_BOLD_ITALIC_RE.sub("", out)
        out = _PIPE_RE.sub(", ", out)

        # Turn line breaks into natural spoken pauses
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        spoken_parts: List[str] = []
        for line in lines:
            if line[-1] not in ".!?।॥۔؟،؛,;:-":
                spoken_parts.append(line + ".")
            else:
                spoken_parts.append(line)

        joined = " ".join(spoken_parts)
        joined = _MULTI_SPACE_RE.sub(" ", joined).strip()
        return joined


class StreamingSpeechChunker:
    """Incrementally extracts speakable sentence/clause chunks from streamed LLM text."""

    def __init__(self, *, min_chunk_chars: int = 24, max_chunk_chars: int = 240) -> None:
        self._min_chunk_chars = min_chunk_chars
        self._max_chunk_chars = max_chunk_chars
        self._buffer = ""

    def push_delta(self, delta: str) -> List[str]:
        """Append streamed token delta and return any ready speakable sentences."""
        if not delta:
            return []
        self._buffer += delta
        ready: List[str] = []

        while True:
            match = _SENTENCE_BOUNDARY_RE.search(self._buffer)
            if match and match.end() >= self._min_chunk_chars:
                candidate = self._buffer[: match.start() + 1].strip()
                self._buffer = self._buffer[match.end() :]
                cleaned = ResponseFormatter.format_for_speech(candidate)
                if cleaned:
                    ready.append(cleaned)
                continue

            if len(self._buffer) >= self._max_chunk_chars:
                # Split at last whitespace before max_chunk_chars
                cut = self._buffer.rfind(" ", self._min_chunk_chars, self._max_chunk_chars)
                if cut == -1:
                    cut = self._max_chunk_chars
                candidate = self._buffer[:cut].strip()
                self._buffer = self._buffer[cut:].lstrip()
                cleaned = ResponseFormatter.format_for_speech(candidate)
                if cleaned:
                    ready.append(cleaned)
                continue

            break

        return ready

    def flush(self) -> str:
        """Flush remaining buffered text at end of assistant turn."""
        remaining = ResponseFormatter.format_for_speech(self._buffer)
        self._buffer = ""
        return remaining
