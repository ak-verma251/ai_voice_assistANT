# HunarLink Real-Time WebSocket & Binary Audio Protocol (`hlva_v1`)

**WebSocket Endpoint:** `WS /api/v1/voice/ws`  
**REST Companion Endpoints:** `GET /api/v1/voice/health`, `GET /api/v1/voice/languages`, `POST /api/v1/voice/transcribe`, `POST /api/v1/voice/tts/stream`

---

## 1. Strict Frame Separation Rule

To prevent mixing arbitrary binary and JSON frames:

- **WebSocket TEXT frames (`opcode 0x1`)** MUST be UTF-8 JSON objects validated against Pydantic schemas (`backend/app/voice/schemas/events.py`).
- **WebSocket BINARY frames (`opcode 0x2`)** MUST strictly carry uplink audio matching the `binary_framing` mode negotiated in `session.start` (default `hlva_v1`). Malformed binary frames never crash the socket and return `assistant.error(code=..., recoverable=True)`.

---

## 2. Binary Uplink Audio Frame Format (`hlva_v1`)

16-byte little-endian header followed immediately by mono signed 16-bit little-endian PCM (`pcm_s16le` / `linear16`) samples:

| Offset | Size | Type | Value / Description |
| :--- | :--- | :--- | :--- |
| `0` | 4 B | `char[4]` | Magic bytes `"HLVA"` (`0x48 0x4C 0x56 0x41`) |
| `4` | 1 B | `uint8` | Protocol version (`1`) |
| `5` | 1 B | `uint8` | Codec ID (`1 = pcm_s16le` mono) |
| `6` | 2 B | `uint16` | Reserved flags (`0`) |
| `8` | 4 B | `uint32` | Monotonic frame sequence number (`seq`) |
| `12` | 4 B | `uint32` | Sample rate in Hz (`16000` or `8000`) |
| `16` | `N` B | `int16[]` | Mono `pcm_s16le` payload (`N` even, `2 <= N <= 32768`) |

- Recommended capture chunk size: `80 ms` at `16000 Hz` (`1280` samples = `2560` PCM bytes + `16` header bytes = `2576` bytes).
- This directly matches Sarvam `saaras:v4` Realtime Streaming (`encoding="linear16"`, `sample_rate="16000"` or `"8000"`, mono) without server-side transcoding.

---

## 3. JSON Control & Downlink Events

### Client -> Server

| `type` | Key Fields | Purpose |
| :--- | :--- | :--- |
| `session.start` | `preferred_language`, `speaker`, `sample_rate`, `binary_framing`, `tts_codec`, `tts_sample_rate`, `native_fallback_enabled`, `auth_token`, `page_context`, `resume_session_id` | Initialize session & receive `session.ready`. Required before binary audio. |
| `audio.chunk` | `audio_b64`, `seq`, `sample_rate`, `encoding` | Optional JSON base64 fallback for test harnesses. |
| `audio.end` | `turn_id` | Explicit end-of-turn signal (triggers flush / REST fallback if needed). |
| `conversation.cancel` | `response_id`, `reason` | Explicit user barge-in / stop command. |
| `language.change` | `preferred_language`, `speaker` | Mid-conversation language/speaker switch without losing context. |
| `session.end` | `reason` | Graceful close and ephemeral audio buffer cleanup. |

### Server -> Client

| `type` | Key Fields | Purpose |
| :--- | :--- | :--- |
| `session.ready` | `session_id`, `user_role`, `active_language`, `tts_mode`, `sarvam_tts_supported`, `native_voice_candidates`, `audio_protocol`, `capabilities` | Confirms negotiated audio & TTS routing capabilities. |
| `transcript.partial` | `session_id`, `turn_id`, `text`, `detected_language` | Interim streaming STT update. |
| `transcript.final` | `session_id`, `turn_id`, `text`, `detected_language`, `confidence` | Final recognized utterance text. |
| `assistant.thinking` | `session_id`, `response_id`, `stage`, `tool_name` | Indicates reasoning, tool execution, or TTS synthesis. |
| `assistant.text` | `session_id`, `response_id`, `delta`, `full_text`, `is_final`, `language_code`, `tts_mode`, `native_voice_candidates`, `requires_confirmation` | Streaming text response + client fallback metadata. |
| `assistant.audio.chunk` | `session_id`, `response_id`, `seq`, `codec`, `sample_rate`, `audio_b64` | Progressive TTS audio payload tagged for stale-chunk fencing. |
| `assistant.audio.complete` | `session_id`, `response_id`, `total_chunks`, `tts_mode`, `latency_ms` | Marks end of TTS audio stream for `response_id`. |
| `assistant.interrupted` | `session_id`, `response_id`, `reason` | Confirms cancellation of active LLM/TTS turn on barge-in. |
| `assistant.error` | `session_id`, `code`, `message`, `recoverable`, `response_id` | Structured recoverable or fatal error event. |

---

## 4. Barge-In & Stale-Audio Fencing

1. Both server (`VADManager` RMS speech onset + Sarvam `vad.start`) and client (`conversation.cancel`) can cancel an active `response_id`.
2. On cancellation, `VoiceSessionHandler` sets `cancel_event`, clears `_active_response_id`, cancels the active asyncio task, and emits `assistant.interrupted(session_id, response_id)`.
3. Every chunk emission checks `_active_response_id == response_id`, and `VoiceSocketClient` + `useAudioPlayback` verify `(session_id, response_id)` on every incoming chunk—guaranteeing old audio never plays after interruption.
