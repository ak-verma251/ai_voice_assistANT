import assert from "node:assert/strict";
import test from "node:test";

import {
  ALL_SUPPORTED_LANGUAGES,
  PRIORITY_LANGUAGES,
  getLanguageConfig,
} from "../../frontend/src/voice-assistant/config/languages.js";
import {
  selectMatchingNativeVoice,
  speakWithNativeFallback,
  stopNativeSpeech,
} from "../../frontend/src/voice-assistant/services/nativeSpeechFallback.js";

class MockUtterance {
  constructor(text) {
    this.text = text;
    this.voice = null;
    this.lang = "";
    this.rate = 1;
    this.pitch = 1;
    this.volume = 1;
    this.onend = null;
    this.onerror = null;
  }
}

test("language registry covers 6 priority + 17 scheduled languages with accurate TTS support", () => {
  assert.equal(PRIORITY_LANGUAGES.length, 6);
  assert.equal(ALL_SUPPORTED_LANGUAGES.length, 23);

  assert.equal(getLanguageConfig("hi-IN").sarvamTtsSupported, true);
  assert.equal(getLanguageConfig("pa-IN").sarvamTtsSupported, true);
  assert.equal(getLanguageConfig("en-IN").sarvamTtsSupported, true);

  for (const code of ["doi-IN", "ks-IN", "ur-IN"]) {
    const cfg = getLanguageConfig(code);
    assert.equal(cfg.sttSupported, true);
    assert.equal(cfg.sarvamTtsSupported, false);
    assert.equal(cfg.nativeFallbackAvailable, true);
  }
});

test("selectMatchingNativeVoice never uses unrelated Hindi/English voice for Dogri, Kashmiri, or Urdu", () => {
  const deviceVoices = [
    { name: "Microsoft Heera", lang: "en-IN", localService: true },
    { name: "Microsoft Hemant", lang: "hi-IN", localService: true },
  ];

  for (const lang of ["doi-IN", "ks-IN", "ur-IN"]) {
    const match = selectMatchingNativeVoice(deviceVoices, lang);
    assert.equal(match.available, false);
    assert.equal(match.voice, null);
    assert.equal(match.matchType, "none");
    assert.match(match.reason, /no suitable voice installed/i);
  }
});

test("selectMatchingNativeVoice picks same-language regional Urdu voice when installed", () => {
  const deviceVoices = [
    { name: "Microsoft Hemant", lang: "hi-IN", localService: true },
    { name: "Microsoft Asad", lang: "ur-PK", localService: false },
  ];

  const match = selectMatchingNativeVoice(deviceVoices, "ur-IN");
  assert.equal(match.available, true);
  assert.equal(match.voice.name, "Microsoft Asad");
  assert.equal(match.matchType, "candidate");
});

test("speakWithNativeFallback reports voice unavailability cleanly without calling speak()", async () => {
  let speakCalled = false;
  const mockSynth = {
    getVoices: () => [{ name: "Google US English", lang: "en-US", localService: false }],
    speak: () => {
      speakCalled = true;
    },
    cancel: () => {},
  };

  const result = await speakWithNativeFallback("کٲشُر متن", "ks-IN", {
    speechSynthesis: mockSynth,
    SpeechSynthesisUtterance: MockUtterance,
  });

  assert.equal(speakCalled, false);
  assert.equal(result.ok, false);
  assert.equal(result.status, "voice_unavailable");
  assert.equal(result.textKeptAvailable, true);
});

test("speakWithNativeFallback respects enabled=false and missing speechSynthesis API", async () => {
  const disabled = await speakWithNativeFallback("Test", "ur-IN", { enabled: false });
  assert.equal(disabled.ok, false);
  assert.equal(disabled.status, "disabled");
  assert.equal(disabled.textKeptAvailable, true);

  const missingApi = await speakWithNativeFallback("Test", "ur-IN", {
    speechSynthesis: null,
    SpeechSynthesisUtterance: null,
  });
  assert.equal(missingApi.ok, false);
  assert.equal(missingApi.status, "api_unavailable");
  assert.equal(missingApi.textKeptAvailable, true);
});

test("speakWithNativeFallback awaits voiceschanged and plays matching voice cleanly", async () => {
  let voices = [];
  let listener = null;
  let cancelled = false;
  let resumed = false;
  let spokenUtterance = null;

  const mockSynth = {
    getVoices: () => voices,
    addEventListener: (evt, fn) => {
      if (evt === "voiceschanged") listener = fn;
    },
    removeEventListener: () => {
      listener = null;
    },
    cancel: () => {
      cancelled = true;
    },
    resume: () => {
      resumed = true;
    },
    speak: (utt) => {
      spokenUtterance = utt;
      setTimeout(() => utt.onend && utt.onend(), 10);
    },
  };

  setTimeout(() => {
    voices = [{ name: "Urdu Voice", lang: "ur-IN", localService: true }];
    if (listener) listener();
  }, 15);

  const outcome = await speakWithNativeFallback("السلام علیکم", "ur-IN", {
    speechSynthesis: mockSynth,
    SpeechSynthesisUtterance: MockUtterance,
    voiceLoadTimeoutMs: 500,
  });

  assert.equal(cancelled, true);
  assert.equal(resumed, true);
  assert.equal(outcome.ok, true);
  assert.equal(outcome.status, "completed");
  assert.equal(outcome.voiceName, "Urdu Voice");
  assert.equal(spokenUtterance.lang, "ur-IN");

  stopNativeSpeech(mockSynth);
});
