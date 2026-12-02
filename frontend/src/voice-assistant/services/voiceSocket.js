/**
 * Typed WebSocket client for HunarLink Voice Gateway with reconnect backoff & response_id fencing.
 */

import { DEFAULT_VOICE_CONFIG } from "../config/voiceConfig.js";
import { packHlvaBinaryFrame } from "./audioProcessor.js";

export class VoiceSocketClient {
  constructor(options = {}) {
    this.wsUrl = options.wsUrl || DEFAULT_VOICE_CONFIG.wsUrl;
    this.WebSocketCtor =
      options.WebSocketCtor || (typeof WebSocket !== "undefined" ? WebSocket : null);
    this.maxReconnectAttempts =
      options.reconnectMaxAttempts ?? DEFAULT_VOICE_CONFIG.reconnectMaxAttempts;
    this.baseDelayMs =
      options.reconnectBaseDelayMs ?? DEFAULT_VOICE_CONFIG.reconnectBaseDelayMs;
    this.maxDelayMs =
      options.reconnectMaxDelayMs ?? DEFAULT_VOICE_CONFIG.reconnectMaxDelayMs;

    this.ws = null;
    this.sessionId = null;
    this.resumeToken = null;
    this.sessionReady = false;
    this.activeResponseId = null;
    this.seqCounter = 0;
    this.reconnectAttempts = 0;
    this.manualClose = false;
    this.reconnectTimer = null;
    this.lastSessionConfig = null;

    this.onStatusChange = options.onStatusChange || (() => {});
    this.onEvent = options.onEvent || (() => {});
    this.onError = options.onError || (() => {});
  }

  connect(sessionConfig = {}) {
    if (!this.WebSocketCtor) {
      throw new Error("WebSocket is not available in this environment.");
    }
    this.manualClose = false;
    this.sessionReady = false;
    this.lastSessionConfig = { ...sessionConfig };
    clearTimeout(this.reconnectTimer);
    this._openSocket();
  }

  reconnect() {
    if (!this.WebSocketCtor) {
      throw new Error("WebSocket is not available in this environment.");
    }
    this.manualClose = false;
    this.sessionReady = false;
    this.reconnectAttempts = 0;
    clearTimeout(this.reconnectTimer);
    if (this.ws) {
      try {
        this.ws.onclose = null;
        this.ws.close(1000, "manual_reconnect");
      } catch (_err) {}
      this.ws = null;
    }
    this._openSocket();
  }

  _openSocket() {
    this.sessionReady = false;
    this.onStatusChange(this.reconnectAttempts > 0 ? "reconnecting" : "connecting");
    const socket = new this.WebSocketCtor(this.wsUrl);
    socket.binaryType = "arraybuffer";
    this.ws = socket;

    socket.onopen = () => {
      this.reconnectAttempts = 0;
      this.onStatusChange("connected");
      const cfg = this.lastSessionConfig || {};
      this.sendJson({
        type: "session.start",
        preferred_language: cfg.preferredLanguage || "auto",
        speaker: cfg.speaker || null,
        sample_rate: cfg.sampleRate || DEFAULT_VOICE_CONFIG.targetSampleRate,
        encoding: "linear16",
        binary_framing: cfg.binaryFraming || DEFAULT_VOICE_CONFIG.binaryFraming,
        tts_codec: cfg.ttsCodec || DEFAULT_VOICE_CONFIG.ttsCodec,
        tts_sample_rate: cfg.ttsSampleRate || DEFAULT_VOICE_CONFIG.ttsSampleRate,
        native_fallback_enabled: cfg.nativeFallbackEnabled !== false,
        auth_token: cfg.authToken || null,
        page_context: cfg.pageContext || null,
        resume_session_id: this.sessionId || null,
        resume_token: this.resumeToken || null
      });
    };

    socket.onmessage = (msgEvent) => {
      if (typeof msgEvent.data !== "string") return;
      let evt;
      try {
        evt = JSON.parse(msgEvent.data);
      } catch (_err) {
        return;
      }

      if (evt.type === "session.ready") {
        this.sessionId = evt.session_id;
        if (evt.resume_token) {
          this.resumeToken = evt.resume_token;
        }
        this.sessionReady = true;
        this.onStatusChange("ready");
      } else if (evt.type === "assistant.thinking" || evt.type === "assistant.text") {
        if (evt.response_id) {
          this.activeResponseId = evt.response_id;
        }
      } else if (evt.type === "assistant.audio.chunk") {
        // Stale-audio fence: drop any chunk belonging to another session or cancelled response_id
        if (
          (this.sessionId && evt.session_id && evt.session_id !== this.sessionId) ||
          (this.activeResponseId && evt.response_id && evt.response_id !== this.activeResponseId)
        ) {
          return;
        }
      } else if (evt.type === "assistant.interrupted") {
        if (!evt.response_id || evt.response_id === this.activeResponseId) {
          this.activeResponseId = null;
        }
      }

      this.onEvent(evt);
    };

    socket.onerror = (err) => {
      this.onError(err);
    };

    socket.onclose = () => {
      this.ws = null;
      this.sessionReady = false;
      if (this.manualClose) {
        this.onStatusChange("disconnected");
        return;
      }
      this._scheduleReconnect();
    };
  }

  _scheduleReconnect() {
    if (this.reconnectAttempts >= this.maxReconnectAttempts) {
      this.onStatusChange("failed");
      return;
    }
    const delay = Math.min(
      this.baseDelayMs * Math.pow(2, this.reconnectAttempts),
      this.maxDelayMs
    );
    this.reconnectAttempts += 1;
    this.onStatusChange("reconnecting");
    this.reconnectTimer = setTimeout(() => {
      if (!this.manualClose) {
        this._openSocket();
      }
    }, delay);
  }

  sendJson(payload) {
    if (!this.ws || this.ws.readyState !== 1) return false;
    this.ws.send(JSON.stringify(payload));
    return true;
  }

  sendAudioChunk(pcmBytes, sampleRate = DEFAULT_VOICE_CONFIG.targetSampleRate) {
    if (!this.ws || this.ws.readyState !== 1 || !this.sessionReady) return false;
    const seq = this.seqCounter++;
    const framing = this.lastSessionConfig?.binaryFraming || DEFAULT_VOICE_CONFIG.binaryFraming;
    if (framing === "raw_pcm") {
      this.ws.send(pcmBytes instanceof Uint8Array ? pcmBytes.buffer : pcmBytes);
    } else {
      this.ws.send(packHlvaBinaryFrame(pcmBytes, { seq, sampleRate }));
    }
    return true;
  }

  sendAudioEnd(turnId = null) {
    return this.sendJson({ type: "audio.end", turn_id: turnId });
  }

  cancelResponse(reason = "user_cancel") {
    const cancelledId = this.activeResponseId;
    this.activeResponseId = null;
    return this.sendJson({
      type: "conversation.cancel",
      response_id: cancelledId,
      reason
    });
  }

  changeLanguage(preferredLanguage, speaker = null) {
    if (this.lastSessionConfig) {
      this.lastSessionConfig.preferredLanguage = preferredLanguage;
      this.lastSessionConfig.speaker = speaker;
    }
    return this.sendJson({
      type: "language.change",
      preferred_language: preferredLanguage,
      speaker
    });
  }

  clearSession(reason = "user_clear") {
    this.activeResponseId = null;
    return this.sendJson({ type: "session.clear", reason });
  }

  disconnect(reason = "client_closed") {
    this.manualClose = true;
    clearTimeout(this.reconnectTimer);
    if (this.ws && this.ws.readyState === 1) {
      this.sendJson({ type: "session.end", reason });
    }
    if (this.ws) {
      try {
        this.ws.close(1000, reason);
      } catch (_err) {}
    }
    this.ws = null;
    this.sessionId = null;
    this.resumeToken = null;
    this.sessionReady = false;
    this.activeResponseId = null;
    this.onStatusChange("disconnected");
  }
}
