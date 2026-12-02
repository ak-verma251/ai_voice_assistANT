/**
 * Web Speech API (`window.speechSynthesis`) Native TTS Fallback Service
 *
 * Used strictly when Sarvam Bulbul v4 Flash does not support the selected language
 * (e.g., Dogri, Kashmiri, Urdu) or when server TTS audio generation fails.
 *
 * Safety invariants:
 * 1. Configurable (`enabled`, `allowSameLanguageRegionFallback`, `rate`, `pitch`, `volume`).
 * 2. Inspects installed device voices before speaking.
 * 3. Selects only an exact or same-language voice — NEVER silently speaks one
 *    language (e.g., Kashmiri/Dogri/Urdu) using an unrelated voice (e.g., Hindi/English).
 * 4. Clearly reports unavailability while keeping conversation text visible.
 */

import {
  getLanguageConfig,
  getNativeVoiceCandidates,
  normalizeBcp47Tag
} from "../config/languages.js";

export const DEFAULT_NATIVE_FALLBACK_CONFIG = {
  enabled: true,
  allowSameLanguageRegionFallback: true,
  rate: 1.0,
  pitch: 1.0,
  volume: 1.0,
  voiceLoadTimeoutMs: 750
};

// Keep strong references to live utterances until completion to prevent Chromium GC mid-speech drops.
const _activeUtterances = new Set();

function getGlobalSpeechSynthesis(overrideSynthesis) {
  if (overrideSynthesis !== undefined) {
    return overrideSynthesis;
  }
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    return window.speechSynthesis;
  }
  return null;
}

function getUtteranceConstructor(overrideCtor) {
  if (overrideCtor !== undefined) {
    return overrideCtor;
  }
  if (typeof window !== "undefined" && typeof window.SpeechSynthesisUtterance === "function") {
    return window.SpeechSynthesisUtterance;
  }
  return null;
}

export function isNativeSpeechSupported(overrideSynthesis) {
  const synth = getGlobalSpeechSynthesis(overrideSynthesis);
  return Boolean(synth && typeof synth.speak === "function" && typeof synth.getVoices === "function");
}

export async function loadAvailableVoices(overrideSynthesis, timeoutMs = 750) {
  const synth = getGlobalSpeechSynthesis(overrideSynthesis);
  if (!synth || typeof synth.getVoices !== "function") {
    return [];
  }

  const initial = synth.getVoices() || [];
  if (initial.length > 0) {
    return initial;
  }

  if (typeof synth.addEventListener !== "function") {
    return initial;
  }

  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (typeof synth.removeEventListener === "function") {
        synth.removeEventListener("voiceschanged", onVoicesChanged);
      }
      resolve(synth.getVoices() || []);
    };
    const onVoicesChanged = () => finish();
    const timer = setTimeout(finish, timeoutMs);
    synth.addEventListener("voiceschanged", onVoicesChanged);
  });
}

/**
 * Strictly match an installed browser voice within the same language family only.
 * Returns { available, voice, matchType, reason }.
 */
export function selectMatchingNativeVoice(
  voices,
  languageCode,
  {
    candidates = null,
    allowSameLanguageRegionFallback = true
  } = {}
) {
  const targetNorm = normalizeBcp47Tag(languageCode);
  const langCfg = getLanguageConfig(languageCode);
  const langLabel = langCfg ? `${langCfg.name} (${langCfg.code})` : languageCode;

  if (!targetNorm || !Array.isArray(voices) || voices.length === 0) {
    return {
      available: false,
      voice: null,
      matchType: "none",
      reason: `No speech synthesis voices are installed on this device for ${langLabel}.`
    };
  }

  const candidateTags = (candidates && candidates.length > 0
    ? candidates
    : getNativeVoiceCandidates(languageCode)
  ).map(normalizeBcp47Tag);

  const targetPrimary = targetNorm.split("-")[0];

  // 1. Exact locale or candidate match (prefer local OS voice over remote)
  for (const candidate of candidateTags) {
    const exactMatches = voices.filter((v) => normalizeBcp47Tag(v?.lang) === candidate);
    if (exactMatches.length > 0) {
      const preferred = exactMatches.find((v) => v.localService) || exactMatches[0];
      return {
        available: true,
        voice: preferred,
        matchType: candidate === targetNorm ? "exact" : "candidate",
        reason: null
      };
    }
  }

  // 2. Same-language primary subtag match (e.g., ur-PK for ur-IN; never hi-IN for ur-IN/ks-IN/doi-IN)
  if (allowSameLanguageRegionFallback && targetPrimary) {
    const familyMatches = voices.filter((v) => {
      const voicePrimary = normalizeBcp47Tag(v?.lang).split("-")[0];
      return voicePrimary && voicePrimary === targetPrimary;
    });
    if (familyMatches.length > 0) {
      const preferred = familyMatches.find((v) => v.localService) || familyMatches[0];
      return {
        available: true,
        voice: preferred,
        matchType: "same_language_region",
        reason: null
      };
    }
  }

  return {
    available: false,
    voice: null,
    matchType: "none",
    reason: `Device has no suitable voice installed for ${langLabel}; keeping text response visible without audio.`
  };
}

export function stopNativeSpeech(overrideSynthesis) {
  _activeUtterances.clear();
  const synth = getGlobalSpeechSynthesis(overrideSynthesis);
  if (synth && typeof synth.cancel === "function") {
    try {
      synth.cancel();
    } catch (_err) {
      // Ignore browser cancel errors during cleanup
    }
  }
}

/**
 * Speak text using Web Speech API when enabled and a matching voice exists.
 * Never throws; always returns a structured outcome with `textKeptAvailable: true`.
 */
export async function speakWithNativeFallback(text, languageCode, options = {}) {
  const config = { ...DEFAULT_NATIVE_FALLBACK_CONFIG, ...options };
  const cleanedText = String(text || "").trim();

  if (!cleanedText) {
    return {
      ok: false,
      status: "empty_text",
      languageCode,
      textKeptAvailable: true,
      message: "Nothing to speak."
    };
  }

  if (!config.enabled) {
    return {
      ok: false,
      status: "disabled",
      languageCode,
      textKeptAvailable: true,
      message: "Native device speech fallback is disabled in settings."
    };
  }

  const synth = getGlobalSpeechSynthesis(options.speechSynthesis);
  const UtteranceCtor = getUtteranceConstructor(options.SpeechSynthesisUtterance);

  if (!isNativeSpeechSupported(synth) || !UtteranceCtor) {
    return {
      ok: false,
      status: "api_unavailable",
      languageCode,
      textKeptAvailable: true,
      message: "Web Speech API (speechSynthesis) is unavailable in this browser; showing text response."
    };
  }

  const voices = await loadAvailableVoices(synth, config.voiceLoadTimeoutMs);
  const selection = selectMatchingNativeVoice(voices, languageCode, {
    candidates: options.candidates,
    allowSameLanguageRegionFallback: config.allowSameLanguageRegionFallback
  });

  if (!selection.available || !selection.voice) {
    return {
      ok: false,
      status: "voice_unavailable",
      languageCode,
      matchType: "none",
      textKeptAvailable: true,
      message: selection.reason
    };
  }

  return new Promise((resolve) => {
    try {
      stopNativeSpeech(synth);
      const utterance = new UtteranceCtor(cleanedText);
      utterance.voice = selection.voice;
      utterance.lang = selection.voice.lang || languageCode;
      utterance.rate = config.rate;
      utterance.pitch = config.pitch;
      utterance.volume = config.volume;
      _activeUtterances.add(utterance);

      let finished = false;
      const finalize = (payload) => {
        if (finished) return;
        finished = true;
        clearTimeout(watchdogTimer);
        _activeUtterances.delete(utterance);
        resolve(payload);
      };

      const watchdogMs = Math.max(15000, cleanedText.length * 180 + 5000);
      const watchdogTimer = setTimeout(() => {
        finalize({
          ok: true,
          status: "timeout_completed",
          languageCode,
          voiceName: selection.voice.name || "default",
          voiceLang: selection.voice.lang || languageCode,
          matchType: selection.matchType,
          textKeptAvailable: true
        });
      }, watchdogMs);
      watchdogTimer.unref?.();

      utterance.onend = () => {
        finalize({
          ok: true,
          status: "completed",
          languageCode,
          voiceName: selection.voice.name || "default",
          voiceLang: selection.voice.lang || languageCode,
          matchType: selection.matchType,
          textKeptAvailable: true
        });
      };

      utterance.onerror = (event) => {
        const errName = event?.error || "synthesis_error";
        finalize({
          ok: errName === "canceled" || errName === "interrupted",
          status: errName === "canceled" || errName === "interrupted" ? "interrupted" : "synthesis_error",
          languageCode,
          voiceName: selection.voice.name || "default",
          voiceLang: selection.voice.lang || languageCode,
          textKeptAvailable: true,
          message:
            errName === "canceled" || errName === "interrupted"
              ? "Native speech playback interrupted."
              : `Native speech synthesis failed (${errName}); text response remains available.`
        });
      };

      synth.speak(utterance);
      if (typeof synth.resume === "function") {
        synth.resume();
      }
    } catch (err) {
      resolve({
        ok: false,
        status: "synthesis_error",
        languageCode,
        textKeptAvailable: true,
        message: `Native speech fallback error: ${err?.message || "unknown error"}`
      });
    }
  });
}
