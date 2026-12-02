import assert from "node:assert/strict";
import test from "node:test";

import { DEFAULT_VOICE_CONFIG } from "../../frontend/src/voice-assistant/config/voiceConfig.js";
import {
  HLVA_HEADER_SIZE,
  alignPcm16Chunk,
  computeFloat32Rms,
  float32ToPcm16Bytes,
  packHlvaBinaryFrame,
  pcm16BytesToFloat32,
  resampleFloat32,
} from "../../frontend/src/voice-assistant/services/audioProcessor.js";
import { VoiceSocketClient } from "../../frontend/src/voice-assistant/services/voiceSocket.js";

test("audioProcessor resamples 48kHz->16kHz, encodes Int16 PCM, and packs HLVA header", () => {
  const src48k = new Float32Array(4800);
  for (let i = 0; i < src48k.length; i++) {
    src48k[i] = Math.sin((2 * Math.PI * 440 * i) / 48000) * 0.5;
  }

  const dst16k = resampleFloat32(src48k, 48000, 16000);
  assert.equal(dst16k.length, 1600);
  assert.ok(computeFloat32Rms(dst16k) > 0.2);

  const pcmBytes = float32ToPcm16Bytes(dst16k);
  assert.equal(pcmBytes.byteLength, 3200);

  const frame = packHlvaBinaryFrame(pcmBytes, { seq: 42, sampleRate: 16000 });
  assert.equal(frame.byteLength, HLVA_HEADER_SIZE + 3200);

  const view = new DataView(frame);
  assert.equal(String.fromCharCode(view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3)), "HLVA");
  assert.equal(view.getUint8(4), 1); // version
  assert.equal(view.getUint8(5), 1); // pcm_s16le
  assert.equal(view.getUint32(8, true), 42);
  assert.equal(view.getUint32(12, true), 16000);
});

test("VoiceSocketClient handles session.start, binary frames, stale audio filtering, and reconnect", async () => {
  const createdSockets = [];

  class FakeWebSocket {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.sent = [];
      createdSockets.push(this);
      setTimeout(() => {
        this.readyState = 1;
        this.onopen?.();
      }, 5);
    }
    send(data) {
      this.sent.push(data);
    }
    close() {
      this.readyState = 3;
      this.onclose?.();
    }
  }

  const statuses = [];
  const events = [];
  const client = new VoiceSocketClient({
    wsUrl: "ws://localhost:8000/api/v1/voice/ws",
    WebSocketCtor: FakeWebSocket,
    reconnectBaseDelayMs: 20,
    reconnectMaxAttempts: 2,
    onStatusChange: (s) => statuses.push(s),
    onEvent: (e) => events.push(e),
  });

  client.connect({ preferredLanguage: "hi-IN" });
  await new Promise((r) => setTimeout(r, 25));

  const sock1 = createdSockets[0];
  assert.equal(sock1.sent.length, 1);
  const startMsg = JSON.parse(sock1.sent[0]);
  assert.equal(startMsg.type, "session.start");
  assert.equal(startMsg.preferred_language, "hi-IN");
  assert.equal(DEFAULT_VOICE_CONFIG.ttsCodec, "linear16");
  assert.ok(DEFAULT_VOICE_CONFIG.bargeInRmsThreshold >= 0.06);

  // Must not stream binary audio before server confirms session.ready
  assert.equal(client.sendAudioChunk(new Uint8Array(640), 16000), false);

  // Server sends session.ready with opaque resume_token
  sock1.onmessage({
    data: JSON.stringify({
      type: "session.ready",
      session_id: "hlv_test_1",
      resume_token: "tok_abc_123",
      active_language: "hi-IN",
      tts_mode: "sarvam",
      sarvam_tts_supported: true,
    }),
  });
  assert.equal(client.sessionId, "hlv_test_1");
  assert.equal(client.resumeToken, "tok_abc_123");

  // Send binary chunk
  assert.equal(client.sendAudioChunk(new Uint8Array(640), 16000), true);
  assert.ok(sock1.sent[1] instanceof ArrayBuffer);

  // Set active response and verify stale chunk from old response_id is dropped
  sock1.onmessage({
    data: JSON.stringify({
      type: "assistant.thinking",
      session_id: "hlv_test_1",
      response_id: "resp_new",
    }),
  });
  sock1.onmessage({
    data: JSON.stringify({
      type: "assistant.audio.chunk",
      session_id: "hlv_test_1",
      response_id: "resp_stale_old",
      seq: 0,
      codec: "mp3",
      sample_rate: 22050,
      audio_b64: "AAAA",
    }),
  });
  sock1.onmessage({
    data: JSON.stringify({
      type: "assistant.audio.chunk",
      session_id: "hlv_test_1",
      response_id: "resp_new",
      seq: 0,
      codec: "mp3",
      sample_rate: 22050,
      audio_b64: "BBBB",
    }),
  });

  const audioEvents = events.filter((e) => e.type === "assistant.audio.chunk");
  assert.equal(audioEvents.length, 1);
  assert.equal(audioEvents[0].response_id, "resp_new");

  // Simulate unexpected socket drop -> automatic reconnect with resume_session_id & resume_token
  sock1.readyState = 3;
  sock1.onclose();
  await new Promise((r) => setTimeout(r, 45));
  assert.equal(createdSockets.length, 2);
  const resumeMsg = JSON.parse(createdSockets[1].sent[0]);
  assert.equal(resumeMsg.resume_session_id, "hlv_test_1");
  assert.equal(resumeMsg.resume_token, "tok_abc_123");

  // Explicit session clear sends `session.clear`
  assert.equal(client.clearSession("privacy_clear"), true);
  const clearMsg = JSON.parse(createdSockets[1].sent[1]);
  assert.equal(clearMsg.type, "session.clear");
  assert.equal(clearMsg.reason, "privacy_clear");

  client.disconnect("test_done");
  assert.equal(statuses.at(-1), "disconnected");
  assert.equal(client.sessionId, null);
  assert.equal(client.resumeToken, null);
});

test("alignPcm16Chunk and pcm16BytesToFloat32 preserve sample framing across odd chunk splits", () => {
  // 4 signed Int16 samples: [0, 16384, -16384, 32767] -> 8 bytes split as 3 + 5
  const raw = new Uint8Array([0x00, 0x00, 0x00, 0x40, 0x00, 0xc0, 0xff, 0x7f]);
  const c1 = alignPcm16Chunk(raw.subarray(0, 3), null);
  assert.equal(c1.alignedBytes.length, 2);
  assert.equal(c1.nextPendingByte, 0x00);

  const c2 = alignPcm16Chunk(raw.subarray(3), c1.nextPendingByte);
  assert.equal(c2.alignedBytes.length, 6);
  assert.equal(c2.nextPendingByte, null);

  const f1 = pcm16BytesToFloat32(c1.alignedBytes);
  const f2 = pcm16BytesToFloat32(c2.alignedBytes);
  assert.equal(f1.length, 1);
  assert.equal(f2.length, 3);
  assert.equal(f1[0], 0);
  assert.ok(Math.abs(f2[0] - 0.5) < 1e-4);
  assert.ok(Math.abs(f2[1] + 0.5) < 1e-4);
  assert.ok(Math.abs(f2[2] - 32767 / 32768) < 1e-4);
});
