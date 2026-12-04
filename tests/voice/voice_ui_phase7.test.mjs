import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, "../../frontend");
const requireFromFrontend = createRequire(path.join(FRONTEND_DIR, "package.json"));

const React = requireFromFrontend("react");
const { renderToStaticMarkup } = requireFromFrontend("react-dom/server");
const { createServer } = requireFromFrontend("vite");

import {
  PRIMARY_FOCUS_CODES,
  PRIORITY_LANGUAGES,
  getLanguageConfig,
  getSpeakersForLanguage,
  isRtlLanguage,
} from "../../frontend/src/voice-assistant/config/languages.js";
import {
  INITIAL_SESSION_STATE,
  MAX_HISTORY_ITEMS,
  deriveAssistantPhase,
  voiceSessionReducer,
} from "../../frontend/src/voice-assistant/services/sessionState.js";
import { VoiceSocketClient } from "../../frontend/src/voice-assistant/services/voiceSocket.js";

test("Phase 7 sessionState reducer handles transcript streaming, tools, barge-in, errors & bounds", () => {
  let state = INITIAL_SESSION_STATE;
  assert.equal(
    deriveAssistantPhase({
      connectionStatus: "disconnected",
      isCapturing: false,
      isSpeaking: false,
      processingStage: null,
      streamingReply: null,
      errorMessage: null,
    }),
    "idle"
  );

  // Listening -> interim partial -> final user turn
  assert.equal(
    deriveAssistantPhase({
      connectionStatus: "ready",
      isCapturing: true,
      isSpeaking: false,
      processingStage: null,
      streamingReply: null,
      errorMessage: null,
    }),
    "listening"
  );

  state = voiceSessionReducer(state, {
    type: "SERVER_EVENT",
    event: { type: "transcript.partial", text: "Pashmina sh" },
  });
  assert.equal(state.interimTranscript, "Pashmina sh");

  state = voiceSessionReducer(state, {
    type: "SERVER_EVENT",
    event: {
      type: "transcript.final",
      turn_id: "t1",
      text: "Pashmina shawl price",
      detected_language: "en-IN",
    },
  });
  assert.equal(state.interimTranscript, "");
  assert.equal(state.history.length, 1);
  assert.equal(state.history[0].role, "user");

  // Thinking + tool_call indicator
  state = voiceSessionReducer(state, {
    type: "SERVER_EVENT",
    event: {
      type: "assistant.thinking",
      response_id: "r1",
      stage: "tool_call",
      tool_name: "search_products",
    },
  });
  assert.equal(state.activeToolName, "search_products");
  assert.equal(
    deriveAssistantPhase({
      connectionStatus: "ready",
      isCapturing: true,
      isSpeaking: false,
      processingStage: state.processingStage,
      streamingReply: state.streamingReply,
      errorMessage: null,
    }),
    "thinking"
  );

  // Assistant incremental delta -> interrupted partial preserved cleanly
  state = voiceSessionReducer(state, {
    type: "SERVER_EVENT",
    event: {
      type: "assistant.text",
      response_id: "r1",
      delta: "Heritage Ring Pashmina is",
      is_final: false,
      language_code: "en-IN",
      tts_mode: "sarvam",
    },
  });
  assert.ok(state.streamingReply.text.includes("Heritage Ring"));

  state = voiceSessionReducer(state, {
    type: "SERVER_EVENT",
    event: { type: "assistant.interrupted", response_id: "r1", reason: "barge_in" },
  });
  assert.equal(state.streamingReply, null);
  assert.equal(state.processingStage, null);
  assert.equal(state.history.at(-1).interrupted, true);

  // Bounded history trim
  for (let i = 0; i < MAX_HISTORY_ITEMS + 10; i++) {
    state = voiceSessionReducer(state, {
      type: "SERVER_EVENT",
      event: { type: "transcript.final", turn_id: `tx_${i}`, text: `Turn ${i}` },
    });
  }
  assert.equal(state.history.length, MAX_HISTORY_ITEMS);
});

test("Language & voice catalog exposes verified Sarvam speakers only for supported languages", () => {
  const hiSpeakers = getSpeakersForLanguage("hi-IN");
  assert.ok(hiSpeakers.some((s) => s.id === "kavya_hi_conversational"));
  assert.ok(getSpeakersForLanguage("en-IN").some((s) => s.id === "simran_en_customer"));
  assert.ok(getSpeakersForLanguage("pa-IN").some((s) => s.id === "anand_pa_conversation"));

  // Unsupported Sarvam TTS languages still expose zero Sarvam speakers
  assert.deepEqual(getSpeakersForLanguage("doi-IN"), []);
  assert.deepEqual(getSpeakersForLanguage("ks-IN"), []);
  assert.deepEqual(getSpeakersForLanguage("ur-IN"), []);
  assert.equal(getLanguageConfig("ks-IN").gatewayFallbackEngine, "Matcha Neural (Kashmiri)");
  assert.equal(getLanguageConfig("doi-IN").gatewayFallbackEngine, "Local MMS ONNX (Dogri)");

  // Gateway fallback final text enters synthesizing stage instead of clearing immediately
  const synthState = voiceSessionReducer(INITIAL_SESSION_STATE, {
    type: "SERVER_EVENT",
    event: {
      type: "assistant.text",
      response_id: "r_dgo",
      full_text: "एह् पश्मीना शाल ₹36,000 दी ऐ।",
      is_final: true,
      language_code: "doi-IN",
      tts_mode: "gateway_fallback",
    },
  });
  assert.equal(synthState.processingStage, "synthesizing");
  assert.equal(getLanguageConfig("doi-IN").sarvamTtsSupported, false);

  // Focus-language priority order & RTL detection
  assert.deepEqual(PRIMARY_FOCUS_CODES, ["ks-IN", "ur-IN", "doi-IN", "pa-IN"]);
  assert.deepEqual(
    PRIORITY_LANGUAGES.map((l) => l.code),
    ["ks-IN", "ur-IN", "doi-IN", "pa-IN", "hi-IN", "en-IN"]
  );
  assert.equal(getLanguageConfig("ks-IN").focusPrimary, true);
  assert.equal(getLanguageConfig("ur-IN").focusPrimary, true);
  assert.equal(getLanguageConfig("doi-IN").focusPrimary, true);
  assert.equal(getLanguageConfig("pa-IN").focusPrimary, true);
  assert.equal(getLanguageConfig("hi-IN").focusPrimary, false);

  assert.equal(isRtlLanguage("ks-IN", "Hello"), true);
  assert.equal(isRtlLanguage("ur-IN", "Hello"), true);
  assert.equal(isRtlLanguage("doi-IN", "डोगरी"), false);
  assert.equal(isRtlLanguage("pa-IN", "ਪੰਜਾਬੀ"), false);
  assert.equal(isRtlLanguage(null, "کٲشُر شال دکھاؤ"), true);
  assert.equal(isRtlLanguage(null, "Pashmina shawl"), false);
});

test("VoiceSocketClient manual reconnect resets retry counter and re-sends session.start", async () => {
  const sockets = [];
  class FakeWS {
    constructor(url) {
      this.url = url;
      this.readyState = 1;
      this.sent = [];
      sockets.push(this);
      queueMicrotask(() => this.onopen?.());
    }
    send(d) {
      this.sent.push(d);
    }
    close() {
      this.readyState = 3;
    }
  }

  const client = new VoiceSocketClient({
    wsUrl: "ws://localhost:8000/api/v1/voice/ws",
    WebSocketCtor: FakeWS,
  });
  client.connect({ preferredLanguage: "pa-IN", speaker: "anand_pa_conversation" });
  await new Promise((r) => setTimeout(r, 15));
  client.reconnectAttempts = 5;
  client.reconnect();
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(sockets.length, 2);
  assert.equal(client.reconnectAttempts, 0);
  const msg = JSON.parse(sockets[1].sent[0]);
  assert.equal(msg.type, "session.start");
  assert.equal(msg.preferred_language, "pa-IN");
  assert.equal(msg.speaker, "anand_pa_conversation");
});

test("All 7 React Voice UI components render cleanly via Vite SSR without requesting microphone on mount", async () => {
  // Guard navigator.mediaDevices to prove no eager mic request occurs during component mount/render
  let micRequested = false;
  const origNav = globalThis.navigator;
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: {
      mediaDevices: {
        getUserMedia: () => {
          micRequested = true;
          throw new Error("getUserMedia must NEVER be called automatically on mount!");
        },
      },
    },
  });

  const vite = await createServer({
    root: FRONTEND_DIR,
    server: { middlewareMode: true },
    appType: "custom",
    logLevel: "silent",
  });

  try {
    const mod = await vite.ssrLoadModule("/src/voice-assistant/index.js");
    const { VoiceAssistant, ConversationPanel } = mod;

    // 1. Floating launcher mounts idle without opening mic
    const fabHtml = renderToStaticMarkup(
      React.createElement(VoiceAssistant, { userRole: "CUSTOMER", position: "bottom-left" })
    );
    assert.ok(fabHtml.includes("Voice Assistant"));
    assert.equal(micRequested, false);

    // 2. ConversationPanel renders all UI states & controls cleanly
    const panelHtml = renderToStaticMarkup(
      React.createElement(ConversationPanel, {
        position: "bottom-left",
        assistantPhase: "speaking",
        connectionStatus: "failed",
        sessionInfo: { user_role: "CUSTOMER", tts_mode: "sarvam" },
        processingStage: "synthesizing",
        activeToolName: null,
        isCapturing: true,
        isMuted: false,
        permissionState: "denied",
        inputLevel: 0.08,
        isSpeaking: true,
        fallbackNotice: "Device has no suitable voice installed for Dogri (doi-IN).",
        preferredLanguage: "hi-IN",
        selectedSpeaker: "kavya_hi_conversational",
        history: [
          { id: "1", role: "user", text: "Pashmina price?", languageCode: "en-IN" },
          {
            id: "2",
            role: "assistant",
            text: "Heritage Ring Pashmina is ₹36,000.",
            languageCode: "hi-IN",
            ttsMode: "sarvam",
            requiresConfirmation: true,
          },
          {
            id: "3",
            role: "user",
            text: "کٲشُر شال دکھاؤ",
            languageCode: "ks-IN",
          },
        ],
        interimTranscript: "Checking...",
        streamingReply: null,
        errorMessage: "Microphone permission was denied.",
        userRole: "CUSTOMER",
      })
    );

    assert.ok(panelHtml.includes("HunarSathi Voice"));
    assert.ok(panelHtml.includes("Language"));
    assert.ok(panelHtml.includes("Primary Focus (Kashmiri, Urdu, Dogri, Punjabi)"));
    assert.ok(panelHtml.includes("کٲشُر · Kashmiri"));
    assert.ok(panelHtml.includes("اردو · Urdu"));
    assert.ok(panelHtml.includes("डोगरी · Dogri"));
    assert.ok(panelHtml.includes("ਪੰਜਾਬੀ · Punjabi"));
    assert.ok(panelHtml.includes('dir="rtl">کٲشُر شال دکھاؤ</div>'));
    assert.ok(panelHtml.includes('dir="auto">Pashmina price?</div>'));
    assert.ok(panelHtml.includes("kavya_hi_conversational"));
    assert.ok(panelHtml.includes("Dogri"));
    assert.ok(panelHtml.includes("Pashmina price?"));
    assert.ok(panelHtml.includes("₹36,000"));
    assert.ok(panelHtml.includes("Microphone permission was denied."));
    assert.ok(panelHtml.includes("Interrupt"));
    assert.ok(panelHtml.includes("Mute"));
    assert.ok(panelHtml.includes("Reconnect"));
    assert.ok(panelHtml.includes("Clear"));
    assert.equal(panelHtml.includes("Role:"), false);
    assert.equal(panelHtml.includes("Gateway fallback"), false);
    assert.equal(panelHtml.includes("Local MMS ONNX"), false);
    assert.equal(panelHtml.includes("wholesale MOQ quotes"), false);
    assert.equal(micRequested, false);

    // 3. Clean empty-state panel has no cluttered paragraph
    const emptyPanelHtml = renderToStaticMarkup(
      React.createElement(ConversationPanel, {
        position: "bottom-left",
        assistantPhase: "idle",
        connectionStatus: "disconnected",
        preferredLanguage: "doi-IN",
        history: [],
      })
    );
    assert.ok(emptyPanelHtml.includes("Tap Start Conversation to speak."));
    assert.equal(emptyPanelHtml.includes("Gateway fallback"), false);
    assert.equal(emptyPanelHtml.includes("wholesale MOQ quotes"), false);

    // 4. Full-page J.A.R.V.I.S. layout mounts Acoustic Reactor Core directly without requesting mic
    const jarvisHtml = renderToStaticMarkup(
      React.createElement(VoiceAssistant, { layout: "jarvis", userRole: "GUEST" })
    );
    assert.ok(jarvisHtml.includes("ACOUSTIC REACTOR CORE"));
    assert.ok(jarvisHtml.includes("COMMUNICATION LOG // TELEMETRY"));
    assert.ok(jarvisHtml.includes("16.0 kHz PCM16"));
    assert.ok(jarvisHtml.includes("Tap Start Conversation to speak."));
    assert.equal(jarvisHtml.includes("Local MMS ONNX"), false);
    assert.equal(micRequested, false);
  } finally {
    await vite.close();
    if (origNav === undefined) {
      delete globalThis.navigator;
    } else {
      Object.defineProperty(globalThis, "navigator", { configurable: true, value: origNav });
    }
  }
});
