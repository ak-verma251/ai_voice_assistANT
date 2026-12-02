/**
 * Default configuration for the HunarLink Real-Time Voice Client.
 */

export const DEFAULT_VOICE_CONFIG = {
  wsUrl:
    (typeof window !== "undefined" && window.HUNARLINK_VOICE_WS_URL) ||
    "ws://127.0.0.1:8000/api/v1/voice/ws",
  restBaseUrl:
    (typeof window !== "undefined" && window.HUNARLINK_VOICE_API_BASE) ||
    "http://127.0.0.1:8000/api/v1/voice",
  targetSampleRate: 16000,
  chunkDurationMs: 80,
  binaryFraming: "hlva_v1",
  ttsCodec: "linear16",
  ttsSampleRate: 22050,
  reconnectMaxAttempts: 5,
  reconnectBaseDelayMs: 800,
  reconnectMaxDelayMs: 12000,
  bargeInRmsThreshold: 0.065,
  bargeInConsecutiveFrames: 3
};
