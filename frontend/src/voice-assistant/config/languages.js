/**
 * HunarLink Voice Assistant — Client Language Capability Registry
 *
 * Mirrors backend `language_manager.py` capability boundaries:
 * - Sarvam Saaras v4 STT supports all 23 listed languages.
 * - Sarvam Bulbul v4 Flash TTS supports 11 languages ONLY.
 * - Dogri (doi-IN), Kashmiri (ks-IN), Urdu (ur-IN), and the remaining 9
 *   scheduled languages do NOT have Sarvam TTS support and use Web Speech API
 *   fallback with strict same-language voice matching.
 */

export const PRIMARY_FOCUS_CODES = ["ks-IN", "ur-IN", "doi-IN", "pa-IN"];

export const PRIORITY_LANGUAGES = [
  {
    code: "ks-IN",
    name: "Kashmiri",
    nativeName: "کٲشُر",
    priority: true,
    focusPrimary: true,
    rtl: true,
    sttSupported: true,
    translationSupported: true,
    llmSupported: true,
    sarvamTtsSupported: false,
    gatewayFallbackEngine: "Matcha Neural (Kashmiri)",
    nativeFallbackAvailable: true,
    nativeVoiceCandidates: ["ks-IN", "ks-Arab", "ks-Deva", "ks"]
  },
  {
    code: "ur-IN",
    name: "Urdu",
    nativeName: "اردو",
    priority: true,
    focusPrimary: true,
    rtl: true,
    sttSupported: true,
    translationSupported: true,
    llmSupported: true,
    sarvamTtsSupported: false,
    gatewayFallbackEngine: "Edge Neural (Urdu)",
    nativeFallbackAvailable: true,
    nativeVoiceCandidates: ["ur-IN", "ur-PK", "ur"]
  },
  {
    code: "doi-IN",
    name: "Dogri",
    nativeName: "डोगरी",
    priority: true,
    focusPrimary: true,
    rtl: false,
    sttSupported: true,
    translationSupported: true,
    llmSupported: true,
    sarvamTtsSupported: false,
    gatewayFallbackEngine: "Local MMS ONNX (Dogri)",
    nativeFallbackAvailable: true,
    nativeVoiceCandidates: ["doi-IN", "doi"]
  },
  {
    code: "pa-IN",
    name: "Punjabi",
    nativeName: "ਪੰਜਾਬੀ",
    priority: true,
    focusPrimary: true,
    rtl: false,
    sttSupported: true,
    translationSupported: true,
    llmSupported: true,
    sarvamTtsSupported: true,
    nativeFallbackAvailable: true,
    nativeVoiceCandidates: ["pa-IN", "pa-Guru-IN", "pa-PK", "pa"]
  },
  {
    code: "hi-IN",
    name: "Hindi",
    nativeName: "हिन्दी",
    priority: true,
    focusPrimary: false,
    rtl: false,
    sttSupported: true,
    translationSupported: true,
    llmSupported: true,
    sarvamTtsSupported: true,
    nativeFallbackAvailable: true,
    nativeVoiceCandidates: ["hi-IN", "hi"]
  },
  {
    code: "en-IN",
    name: "English (India)",
    nativeName: "English",
    priority: true,
    focusPrimary: false,
    rtl: false,
    sttSupported: true,
    translationSupported: false,
    llmSupported: true,
    sarvamTtsSupported: true,
    nativeFallbackAvailable: true,
    nativeVoiceCandidates: ["en-IN", "en-GB", "en-US", "en"]
  }
];

export const SCHEDULED_LANGUAGES = [
  { code: "bn-IN", name: "Bengali", nativeName: "বাংলা", sarvamTtsSupported: true },
  { code: "ta-IN", name: "Tamil", nativeName: "தமிழ்", sarvamTtsSupported: true },
  { code: "te-IN", name: "Telugu", nativeName: "తెలుగు", sarvamTtsSupported: true },
  { code: "gu-IN", name: "Gujarati", nativeName: "ગુજરાતી", sarvamTtsSupported: true },
  { code: "kn-IN", name: "Kannada", nativeName: "ಕನ್ನಡ", sarvamTtsSupported: true },
  { code: "ml-IN", name: "Malayalam", nativeName: "മലയാളം", sarvamTtsSupported: true },
  { code: "mr-IN", name: "Marathi", nativeName: "मराठी", sarvamTtsSupported: true },
  { code: "od-IN", name: "Odia", nativeName: "ଓଡ଼ିଆ", sarvamTtsSupported: true },
  { code: "as-IN", name: "Assamese", nativeName: "অসমীয়া", sarvamTtsSupported: false },
  { code: "ne-IN", name: "Nepali", nativeName: "नेपाली", sarvamTtsSupported: false },
  { code: "kok-IN", name: "Konkani", nativeName: "कोंकणी", sarvamTtsSupported: false },
  { code: "sd-IN", name: "Sindhi", nativeName: "سنڌي", sarvamTtsSupported: false },
  { code: "sa-IN", name: "Sanskrit", nativeName: "संस्कृतम्", sarvamTtsSupported: false },
  { code: "sat-IN", name: "Santali", nativeName: "ᱥᱟᱱᱛᱟᱲᱤ", sarvamTtsSupported: false },
  { code: "mni-IN", name: "Manipuri", nativeName: "মৈতৈলোন্", sarvamTtsSupported: false },
  { code: "brx-IN", name: "Bodo", nativeName: "बड़ो", sarvamTtsSupported: false },
  { code: "mai-IN", name: "Maithili", nativeName: "मैथिली", sarvamTtsSupported: false }
].map((item) => {
  const base = item.code.split("-")[0];
  return {
    ...item,
    priority: false,
    sttSupported: true,
    translationSupported: true,
    llmSupported: true,
    nativeFallbackAvailable: true,
    nativeVoiceCandidates: [item.code, base]
  };
});

export const SARVAM_SPEAKERS_BY_LANG = {
  "hi-IN": [
    { id: "kavya_hi_conversational", label: "Kavya (Hindi Conversational)" },
    { id: "aayan_hi_conversational", label: "Aayan (Hindi Conversational)" },
    { id: "shubh_hi_ecomm", label: "Shubh (Hindi Store Guide)" },
    { id: "suchitra_hi_ecomm", label: "Suchitra (Hindi Store Guide)" },
    { id: "simran_hi_assistant", label: "Simran (Hindi Assistant)" },
    { id: "tarun_hi_conversational", label: "Tarun (Hindi Conversational)" }
  ],
  "en-IN": [
    { id: "simran_en_customer", label: "Simran (English Customer)" },
    { id: "ishita_en_customer", label: "Ishita (English Customer)" },
    { id: "dev_en_conversational", label: "Dev (English Conversational)" },
    { id: "shubh_en_narration", label: "Shubh (English Narration)" }
  ],
  "pa-IN": [
    { id: "anand_pa_conversation", label: "Anand (Punjabi Conversational)" },
    { id: "harpreet_pa_narration", label: "Harpreet (Punjabi Narration)" },
    { id: "jaspal_pa_banking", label: "Jaspal (Punjabi Clear)" }
  ],
  "bn-IN": [
    { id: "roopa_bn_conversational", label: "Roopa (Bengali Conversational)" },
    { id: "arnab_bn_conversation", label: "Arnab (Bengali Conversational)" }
  ],
  "gu-IN": [
    { id: "pooja_gu_conversational", label: "Pooja (Gujarati Conversational)" },
    { id: "bhavik_gu_conversation", label: "Bhavik (Gujarati Conversational)" }
  ],
  "kn-IN": [
    { id: "chaitra_kn_conversation", label: "Chaitra (Kannada Conversational)" },
    { id: "chetan_kn_conversation", label: "Chetan (Kannada Conversational)" }
  ],
  "mr-IN": [
    { id: "ishita_mr_conversational", label: "Ishita (Marathi Conversational)" },
    { id: "nilesh_mr_conversation", label: "Nilesh (Marathi Conversational)" }
  ],
  "ta-IN": [
    { id: "gokul_ta_narration", label: "Gokul (Tamil Narration)" },
    { id: "vijay_ta_narration", label: "Vijay (Tamil Narration)" }
  ],
  "te-IN": [
    { id: "kavitha_te_conversation", label: "Kavitha (Telugu Conversational)" },
    { id: "tarun_te_narration", label: "Tarun (Telugu Narration)" }
  ],
  "ml-IN": [{ id: "shubh_enhi_ads", label: "Shubh (Bulbul Default)" }],
  "od-IN": [{ id: "shubh_enhi_ads", label: "Shubh (Bulbul Default)" }]
};

export const ALL_SUPPORTED_LANGUAGES = [...PRIORITY_LANGUAGES, ...SCHEDULED_LANGUAGES];

const LANGUAGE_MAP = new Map(
  ALL_SUPPORTED_LANGUAGES.map((lang) => [lang.code.toLowerCase(), lang])
);

export function normalizeBcp47Tag(tag) {
  return String(tag || "").trim().replace(/_/g, "-").toLowerCase();
}

export function getLanguageConfig(languageCode) {
  const norm = normalizeBcp47Tag(languageCode);
  if (!norm || norm === "auto" || norm === "unknown") {
    return null;
  }
  if (LANGUAGE_MAP.has(norm)) {
    return LANGUAGE_MAP.get(norm);
  }
  // Match by exact primary subtag only (e.g. "ur" -> "ur-IN", "doi" -> "doi-IN")
  const primary = norm.split("-")[0];
  for (const entry of ALL_SUPPORTED_LANGUAGES) {
    if (entry.code.toLowerCase().split("-")[0] === primary) {
      return entry;
    }
  }
  return null;
}

export function getNativeVoiceCandidates(languageCode) {
  const cfg = getLanguageConfig(languageCode);
  if (cfg) {
    return cfg.nativeVoiceCandidates;
  }
  const norm = String(languageCode || "").trim();
  if (!norm) return [];
  const base = norm.split(/[-_]/)[0];
  return base && base.toLowerCase() !== norm.toLowerCase() ? [norm, base] : [norm];
}

export function getSpeakersForLanguage(languageCode) {
  const cfg = getLanguageConfig(languageCode);
  if (!cfg || !cfg.sarvamTtsSupported) {
    return [];
  }
  return SARVAM_SPEAKERS_BY_LANG[cfg.code] || [];
}

export function isRtlLanguage(languageCode, text = "") {
  const cfg = getLanguageConfig(languageCode);
  if (cfg && (cfg.rtl || cfg.code === "sd-IN")) {
    return true;
  }
  return /[\u0600-\u06FF\u0750-\u077F]/.test(String(text || ""));
}
