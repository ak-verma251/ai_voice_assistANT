# HunarLink Real-Time Multilingual AI Voice Assistant — Architecture & Integration Plan

**Document Status:** Phase 1 Deliverable (Audit, Architecture & Integration Plan)  
**Target Platform:** HunarLink — GI-Certified Jammu & Kashmir Handicrafts Marketplace  
**Active Workspace:** `A:\AI agent\ai_voice_assistANT`  
**Audited HunarLink Repository:** `A:\AI agent\HunarLink website` (Git remote: `https://github.com/ak-verma251/hunarlink-valley-craft.git`, branch `main`)

---

## Executive Audit Summary & Critical Repository Findings

Before designing the voice assistant, the workspace and existing HunarLink codebase were audited directly. Four factual findings shape the integration strategy:

1. **Repository Location Split:**
   - The active workspace `A:\AI agent\ai_voice_assistANT` currently contains only a Python 3.14.4 virtual environment (`.venv`).
   - The existing HunarLink platform resides in the sibling directory `A:\AI agent\HunarLink website`.
   - **Action Needed Before Phase 2:** Confirm whether voice assistant modules should be committed directly inside `A:\AI agent\HunarLink website` (`backend/`, `frontend/src/voice-assistant/`, `docs/`, `tests/`) or developed in `A:\AI agent\ai_voice_assistANT` first.

2. **`fastapi-ecommerce/` Backend Directory Is Currently Empty:**
   - `A:\AI agent\HunarLink website\fastapi-ecommerce` exists on disk as an empty directory with no Python files, MySQL ORM models, or FastAPI routes in the working tree or git history.
   - However, API client contracts already exist in `assets/api-client.js`, `frontend/public/assets/api-client.js`, and `admin-portal/admin.js`, targeting `http://127.0.0.1:8000/api/v1` (JWT auth, `/users/*`, `/products/*`, `/orders/*`, `/cart/*`, `/admin/*`). Note that `assets/api-client.js` comments reference PostgreSQL, whereas the target architecture specifies **FastAPI + MySQL**.
   - **Impact on Phase 6 (Tools):** Because no reusable MySQL models or FastAPI domain services exist on disk yet, Phase 6 must expose a clean **Domain Service / Repository Adapter** behind FastAPI so tools execute strictly through authorized backend service interfaces (ready to bind directly to MySQL/SQLAlchemy tables once `fastapi-ecommerce` services are connected, and backed by verified catalog/session data in local development without touching MySQL directly from the LLM).

3. **React Frontend Currently Runs in `localStorage` Mode (`Zero Backend`):**
   - `frontend/src/services/api.js` implements `api.auth`, `api.user`, `api.products`, `api.orders`, and `api.admin` purely over browser `localStorage` and static `INITIAL_PRODUCTS` (`frontend/src/data/products.js`, 6 featured crafts), issuing synthetic client tokens (`hl_client_jwt_*`).
   - Meanwhile, `frontend/src/components/HunarSathiChatbot.jsx` is a simulated keyword-matching widget (`setTimeout`) that does **not** yet connect to `hunarsathi-chatbot/server.py`.

4. **Existing `hunarsathi-chatbot/` Microservice (`Port 5050`):**
   - `hunarsathi-chatbot/server.py`, `chatbot.py`, and `knowledge_base.py` already implement a FastAPI SSE service using `google-genai>=1.0.0` (`gemini-3.1-flash-lite` + fallback ladder, `ThinkingConfig(thinking_budget=0)`, persistent `genai.Client`, circuit-breaker cooldowns, TTL response cache, and HunarLink domain knowledge).
   - The static HTML storefront (`hunarlink_valley_craft_guild_gi_certified_kashmiri_handicrafts_marketplace.html`) embeds `hunarsathi-chatbot/widget.js`, which connects to `http://127.0.0.1:5050`.
   - **Reuse Strategy:** The new Voice Gateway (`backend/app/voice/`) will reuse the proven Gemini client-warmup, cooldown, and HunarLink domain prompt patterns from `hunarsathi-chatbot/`, while upgrading to structured Gemini tool calling, WebSocket audio streaming, Sarvam AI speech services, and authenticated backend RBAC. `hunarsathi-chatbot/` remains untouched and operational for existing static pages.

---

## 1. Existing Application Architecture

### 1.1 Current Component Inventory (`A:\AI agent\HunarLink website`)

| Layer | Path | Current Technology & Behavior | Integration Touchpoints |
| :--- | :--- | :--- | :--- |
| **React SPA** | `frontend/` | React `19.3.1`, Vite `8.3.6`, `react-router-dom` `7.18.6`, `lucide-react` `1.77.0`. Pages: Home, Product, UserLogin, UserProfile, UserOrders, SellerLogin, SellerDashboard, Wholesale, AdminDashboard. | Mount `<VoiceAssistant />` alongside `<HunarSathiChatbot />` in `frontend/src/App.jsx`; read auth token/user state from `AuthContext.jsx` (`hunarlink_access_token`). |
| **React Data/Auth Service** | `frontend/src/services/api.js`, `frontend/src/context/AuthContext.jsx`, `CartContext.jsx` | Client-side `localStorage` persistence (`hunarlink_access_token`, `hunarlink_auth_user`, `hunarlink_orders`, `hunarlink_react_cart`, etc.). | Voice UI passes active session token & optional page context (e.g., current product ID) without modifying existing auth/cart flows. |
| **Static HTML Portals & API Client** | `index.html`, `product.html`, `auth.html`, `admin-portal/`, `seller-portal/`, `user-portal/`, `wholesale-portal/`, `assets/api-client.js` | Vanilla JS portals; `admin-portal/admin.js` and `assets/api-client.js` target `http://127.0.0.1:8000/api/v1` with Bearer JWT + refresh tokens. | Defines the canonical HunarLink `/api/v1` domain contract for customers, sellers, wholesale listings, procurement lots, GI audits, and orders. |
| **E-Commerce FastAPI Backend** | `fastapi-ecommerce/` | **Empty directory** on disk. Intended host for MySQL + `/api/v1` e-commerce APIs. | Target FastAPI service layer for database-backed product, order, seller, and wholesale operations. |
| **Existing Text Chatbot** | `hunarsathi-chatbot/` | FastAPI (`server.py` on `:5050`), `google-genai` streaming (`chatbot.py`), static craft KB (`knowledge_base.py`), vanilla widget (`widget.js`). | Reference implementation for Gemini `google-genai` low-latency client reuse, model failover, and HunarLink domain constraints. Kept intact. |

---

## 2. Voice Assistant Architecture

### 2.1 High-Level Pipeline

```text
React Voice Interface (frontend/src/voice-assistant/)
  │  AudioWorklet (16 kHz PCM) + JSON control events (WSS)
  │  Web Speech API fallback (speechSynthesis) when Sarvam TTS lacks language
  ▼
FastAPI Voice Gateway (backend/app/voice/routes/)
  │  JWT Auth verification, rate limiting, session_id & response_id tracking
  ▼
Audio Streaming Manager (backend/app/voice/audio/)
  │  VAD / end-of-turn detection, barge-in cancellation, frame routing
  ▼
Sarvam Saaras v4 — Speech Recognition (backend/app/voice/providers/sarvam/)
  │  WSS wss://api.sarvam.ai/speech-to-text/ws (live) & REST /speech-to-text
  ▼
Language Detection & Normalization (backend/app/voice/services/language_manager.py)
  │  Preserves original script/language, handles code-mix, enforces response language
  ▼
Gemini API — Conversation Brain (backend/app/voice/brain/)
  │  google-genai streaming + structured function calling + bounded session memory
  ▼
HunarLink Tool Execution Layer (backend/app/voice/tools/)
  │  RBAC permission_manager, argument validation, ownership checks -> FastAPI Services
  │  (Zero direct LLM -> MySQL access)
  ▼
Response Generation & Formatting (backend/app/voice/brain/response_formatter.py)
  │  Concise spoken output; preserves prices, GI IDs, names, dates verbatim
  ▼
Sarvam Bulbul v4 Flash / Native TTS Fallback
  │  Supported (11 langs incl. hi-IN, pa-IN, en-IN): POST /text-to-speech/stream or WS
  │  Unsupported (doi-IN, ks-IN, ur-IN): metadata signal -> React speechSynthesis fallback
  ▼
Audio Streaming to React (assistant.audio.chunk / assistant.audio.complete)
```

### 2.2 Target Modular Directory Structure

Adapting Section 3 of the specification to the actual repository without altering existing unrelated modules:

```text
backend/
  app/
    voice/
      __init__.py
      config.py                        # Pydantic settings (.env), timeouts, limits, feature flags
      providers/
        __init__.py
        base.py                        # SpeechProviderInterface (STT + TTS + supported languages)
        sarvam/
          __init__.py
          client.py                    # Shared Sarvam SDK / httpx async clients (api-subscription-key)
          speech_to_text.py            # Saaras v4 REST + WS transcription (modes, keyterms)
          text_to_speech.py            # Bulbul v4 Flash HTTP /text-to-speech/stream + WS streaming
          streaming.py                 # Bidirectional async WS session lifecycle & reconnect helpers
          language_config.py           # Verified Saaras v4 (23) & Bulbul v4 Flash (11) capability tables
          exceptions.py                # Typed Sarvam auth, rate-limit, timeout, unsupported-lang errors
      brain/
        __init__.py
        llm_interface.py               # Abstract LLMProviderInterface (replaceable reasoning engine)
        gemini_provider.py             # google-genai async streaming + function calling + circuit breaker
        conversation_manager.py        # Orchestrates STT -> Language -> LLM -> Tools -> TTS turn cycle
        prompt_manager.py              # System persona, language adherence, HunarLink domain guardrails
        response_formatter.py          # Spoken-style sanitization (markdown strip, INR/GI formatting)
        context_manager.py             # Sliding-window turn assembly + product/page context injection
      audio/
        __init__.py
        audio_capture_protocol.py      # PCM frame headers, sample-rate/codec validation
        audio_chunk_manager.py         # Bounded jitter/chunk queue & backpressure control
        audio_encoder.py               # PCM / WAV wrapping when needed for REST fallback
        audio_decoder.py               # Client frame decoding & integrity checks
        vad_manager.py                 # End-of-turn & barge-in energy/Sarvam VAD event coordination
        audio_stream_manager.py        # Per-session active response cancellation & audio routing
      tools/
        __init__.py
        tool_registry.py               # Whitelisted tool schemas & Gemini declaration export
        permission_manager.py          # Role/ownership checks, confirmation gate, SQL-free guard
        product_tools.py               # Search, filter, details, compare, regional artisan discovery
        order_tools.py                 # Authenticated order status, 5-stage tracking, return policy
        seller_tools.py                # Seller profile, listings, sales/order stats, inventory, GI status
        wholesale_tools.py             # Bulk/MOQ search, tiered pricing, wholesale RFQ creation
        user_tools.py                  # User profile & policy Q&A
        service_adapter.py             # Adapter to HunarLink FastAPI/MySQL services (+ dev catalog fallback)
      memory/
        __init__.py
        session_store.py               # Isolated session state (session_id <-> authenticated user_id)
        conversation_history.py        # Bounded turn schema (no raw audio persisted by default)
        context_retriever.py           # Active turn/entity lookup within current session only
        retention_manager.py           # TTL expiry, explicit session deletion, privacy controls
      routes/
        __init__.py
        ws_voice.py                    # WebSocket /api/v1/voice/ws endpoint
        rest_voice.py                  # REST /api/v1/voice/health, /languages, /tts/stream, /transcribe
      schemas/
        __init__.py
        events.py                      # Pydantic v2 models for all Client<->Server WS events
        voice.py                       # REST DTOs, language capability & latency metrics schemas
      services/
        __init__.py
        language_manager.py            # Central multilingual capability matrix & switching logic
        metrics_service.py             # Stage-by-stage latency instrumentation & structured logging

frontend/src/voice-assistant/
  components/
    VoiceAssistant.jsx                 # Floating controller + modal/panel shell
    VoiceButton.jsx                    # Floating mic launcher (explicit user click triggers mic)
    VoiceWaveform.jsx                  # Live mic / playback state indicator
    ConversationPanel.jsx              # Turn history, confirmation prompts, error banners
    LanguageSelector.jsx               # Preferred response language + voice selector
    AudioVisualizer.jsx                # Real-time amplitude bars
    TranscriptDisplay.jsx              # Interim + final transcript & assistant response display
  hooks/
    useAudioCapture.js                 # AudioWorklet mic capture -> 16 kHz Int16 PCM
    useVoiceConnection.js              # WebSocket lifecycle, heartbeat, reconnect with backoff
    useAudioPlayback.js                # Progressive audio playback + instant barge-in stop
    useVoiceAssistant.js               # Unified state machine (idle/listening/thinking/speaking)
  services/
    voiceSocket.js                     # Typed JSON + binary WS client
    audioProcessor.js                  # AudioWorklet processor & linear resampler to 16 kHz PCM
    nativeSpeechFallback.js            # Web Speech API (speechSynthesis) voice matching & reporting
  config/
    languages.js                       # Language UI labels + fallback metadata
    voiceConfig.js                     # WS URL, chunk size, sample rate, reconnect defaults

docs/
  AI_ASSISTANT_ARCHITECTURE.md         # Phase 1 (this document)
  SARVAM_API_CONFIGURATION.md          # Phase 2
  VOICE_ASSISTANT_SECURITY.md          # Phase 10
  VOICE_ASSISTANT_TEST_REPORT.md       # Phase 11
  AWS_VOICE_ASSISTANT_DEPLOYMENT.md    # Phase 12

tests/
  voice/
  providers/
  tools/
  integration/
```

---

## 3. API Communication Flow

### 3.1 Endpoints Exposed by FastAPI Voice Gateway

| Protocol | Path | Purpose | Auth |
| :--- | :--- | :--- | :--- |
| **WebSocket** | `WS /api/v1/voice/ws` | Full-duplex voice session (control JSON + audio frames) | Bearer JWT (query param / subprotocol or `session.start` auth token before audio accepted; validated before opening Sarvam streams) |
| **REST GET** | `GET /api/v1/voice/health` | Gateway readiness, Sarvam/Gemini client warmup status, active sessions | Public health check (no secrets) |
| **REST GET** | `GET /api/v1/voice/languages` | Returns central capability matrix (STT, translation, LLM, Sarvam TTS, native fallback flags) | Public / Authenticated |
| **REST POST** | `POST /api/v1/voice/transcribe` | Short recording / test STT upload via Sarvam REST `/speech-to-text` | Authenticated user |
| **REST POST** | `POST /api/v1/voice/tts/stream` | Proxied streaming TTS from Sarvam `POST https://api.sarvam.ai/text-to-speech/stream` | Authenticated user |
| **REST DELETE** | `DELETE /api/v1/voice/sessions/{session_id}` | Explicit session termination & memory purge | Authenticated owner |

### 3.2 WebSocket Wire Protocol & Framing

To keep control messages and binary audio unambiguous, the WebSocket uses two strict frame rules:

1. **JSON Text Frames (`ws.send_json` / `ws.receive_json`)**: Validated against Pydantic event schemas (`schemas/events.py`). Every server response carries `session_id`, `response_id` (UUID per assistant turn), and `seq` (monotonically increasing chunk sequence).
2. **Binary Audio Frames (`ws.send_bytes` / `ws.receive_bytes`)**:
   - **Client → Server (Uplink):** Raw signed 16-bit little-endian mono PCM (`pcm_s16le`) at `16000 Hz` in `40 ms`–`100 ms` frames (`1280`–`3200` bytes per frame). Optionally prefixed by a fixed 4-byte `uint32` little-endian `turn_seq` or sent purely during an active listening turn with JSON `session.start` / `audio.end` boundaries. Sending pure `pcm_s16le` binary frames after `session.start` eliminates base64 overhead (~33% bandwidth savings) and matches Sarvam's streaming STT requirement directly.
   - **Server → Client (Downlink):** Either:
     - **Option A (JSON envelope for `assistant.audio.chunk`):** `{ "type": "assistant.audio.chunk", "session_id": "...", "response_id": "...", "seq": 12, "codec": "mp3", "sample_rate": 22050, "audio_b64": "..." }`, OR
     - **Option B (Binary header + payload):** `16-byte response_id UUID + 4-byte seq + raw MP3/PCM bytes` preceded by `assistant.audio.start` JSON metadata.
   - **Selected Design:** Use **JSON `assistant.audio.chunk` with explicit `response_id`, `seq`, `codec`, and `audio_b64`** for downlink TTS initially (or compact binary frame with 20-byte header if profiling shows JSON overhead > 2 ms) so `response_id` verification on every audio chunk is atomic and immune to frame-reordering bugs during barge-in! For uplink mic streaming, use **raw binary PCM frames** (`pcm_s16le`, `16 kHz`) paired with JSON control events.

### 3.3 Documented WebSocket Event Catalog

**Client → Server Events:**

| Event `type` | Required Fields | Behavior |
| :--- | :--- | :--- |
| `session.start` | `preferred_language` (BCP-47 or `"auto"`), `speaker` (optional), `auth_token` (if not in WS header), `page_context` (optional route/product ID) | Authenticates user, initializes isolated session, returns `session.ready` with capability flags. |
| `audio.chunk` | Binary PCM frame (or JSON fallback `{ "type": "audio.chunk", "audio_b64": "..." }` for test harnesses) | Appends audio frame to active STT stream; triggers barge-in if assistant is currently speaking and speech onset is detected. |
| `audio.end` | `turn_id` | Signals end of user utterance; flushes Sarvam STT buffer to finalize transcript. |
| `conversation.cancel` | `response_id` (optional) | Immediate user barge-in / stop command; cancels active Gemini stream, tool task, and TTS stream, emits `assistant.interrupted`. |
| `language.change` | `preferred_language`, `speaker` (optional) | Updates session target response language and STT hint (`config.update` or stream rebind) without wiping conversation context. |
| `session.end` | `reason` (optional) | Gracefully closes upstream Sarvam sockets and purges ephemeral session buffers per retention policy. |

**Server → Client Events:**

| Event `type` | Key Payload Fields | Behavior |
| :--- | :--- | :--- |
| `session.ready` | `session_id`, `user_role`, `active_language`, `tts_mode` (`"sarvam"` \| `"native_fallback"`), `capabilities` | Confirms authenticated session and indicates whether Sarvam TTS or browser `speechSynthesis` applies. |
| `transcript.partial` | `turn_id`, `text`, `detected_language` | Interim STT feedback shown live in UI. |
| `transcript.final` | `turn_id`, `text`, `detected_language`, `confidence` | Finalized utterance sent to Conversation Brain. |
| `assistant.thinking` | `response_id`, `stage` (`"reasoning"` \| `"tool_call"`), `tool_name` (optional) | UI processing indicator. |
| `assistant.text` | `response_id`, `delta`, `full_text`, `is_final`, `language_code`, `tts_mode`, `requires_confirmation` | Streaming text tokens; if `tts_mode === "native_fallback"` (or Sarvam TTS fails), client speaks `full_text` via `speechSynthesis`. |
| `assistant.audio.chunk` | `response_id`, `seq`, `codec`, `sample_rate`, `audio_b64` | Progressive TTS audio chunk; client discards immediately if `response_id !== activeResponseId`. |
| `assistant.audio.complete` | `response_id`, `total_chunks`, `latency_ms` | Marks audio stream end and logs turn latency telemetry. |
| `assistant.interrupted` | `response_id`, `reason` (`"barge_in"` \| `"user_cancel"`) | Confirms active response cancellation; client flushes audio queue immediately. |
| `assistant.error` | `code`, `message`, `recoverable`, `response_id` (optional) | Structured non-fatal or fatal error surfaced cleanly in UI. |

### 3.4 Turn Sequence & Barge-In Flow

```text
Client                    Voice Gateway (FastAPI)          Sarvam STT (Saaras v4)       Gemini Brain + Tools        Sarvam TTS (Bulbul v4 Flash)
  │── session.start ─────────▶│                                     │                           │                           │
  │◀─ session.ready ──────────│                                     │                           │                           │
  │                           │── open WS (pcm_s16le, 16kHz) ──────▶│                           │                           │
  │── [binary PCM frames] ───▶│── forward PCM chunks ──────────────▶│                           │                           │
  │◀─ transcript.partial ─────│◀─ interim transcript ───────────────│                           │                           │
  │── audio.end / VAD EOT ───▶│── flush ───────────────────────────▶│                           │                           │
  │◀─ transcript.final ───────│◀─ final transcript + lang_code ─────│                           │                           │
  │◀─ assistant.thinking ─────│                                     │                           │                           │
  │                           │── prompt + history + tool schemas ─────────────────────────────▶│                           │
  │                           │◀─ tool_call(arg validation + RBAC + service_adapter) ───────────│                           │
  │                           │◀─ streamed response text ───────────────────────────────────────│                           │
  │◀─ assistant.text ─────────│                                                                 │                           │
  │                           │── [if Sarvam TTS supported] configure + text chunks ───────────────────────────────────────▶│
  │◀─ assistant.audio.chunk ──│◀─ raw MP3/PCM audio chunks ─────────────────────────────────────────────────────────────────│
  │                           │                                                                 │                           │
  │  [USER SPEAKS / BARGE-IN] │                                                                 │                           │
  │── conversation.cancel ───▶│── cancel asyncio task + abort TTS WS + discard stale chunks ───────────────────────────────✕│
  │◀─ assistant.interrupted ──│                                                                                             │
```

---

## 4. Audio-Processing Pipeline

### 4.1 Verified Sarvam Format Constraints

Per official Sarvam AI documentation (`docs.sarvam.ai`):
- **Saaras v4 WebSocket STT (`wss://api.sarvam.ai/speech-to-text/ws`)**:
  - Accepts **WAV** or **Raw PCM** (`wav`, `pcm_s16le`, `pcm_l16`, `pcm_raw`) ONLY. MP3, OGG, AAC, and WebM/Opus are **not** accepted on the STT WebSocket.
  - Supported sample rates: **`16000 Hz`** (recommended for browser voice) or **`8000 Hz`**. Mismatched sample rates corrupt recognition.
- **Bulbul v4 Flash TTS (`POST https://api.sarvam.ai/text-to-speech/stream` and `wss://api.sarvam.ai/text-to-speech/ws`)**:
  - Output codecs: `mp3` (default), `aac`, `flac`, `linear16`, `mulaw`, `alaw`, `opus`.
  - HTTP streaming sample rates: `8000`, `16000`, `22050` (default), or `24000` Hz.

### 4.2 End-to-End Audio Design (Zero Unnecessary Transcoding)

1. **Browser Capture (`useAudioCapture.js` + `audioProcessor.js`)**:
   - Microphone capture starts **only** on explicit user gesture (click/tap on `VoiceButton`).
   - Browser `AudioContext` + `AudioWorkletNode` captures mic audio with `{ echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }`.
   - Inside the `AudioWorklet`, input Float32 samples (typically `48 kHz` or `44.1 kHz` depending on OS hardware) are downsampled to **`16000 Hz`** mono and quantized to **signed 16-bit little-endian PCM (`Int16Array` / `pcm_s16le`)**.
   - Audio frames are batched at **`80 ms`** intervals (`1280 samples = 2560 bytes`) and sent as WebSocket binary frames. Because browsers emit native `16 kHz` `pcm_s16le`, the FastAPI gateway forwards PCM bytes directly to Sarvam STT **without FFmpeg or server-side transcoding**.
2. **Backend Chunk & VAD Management (`backend/app/voice/audio/`)**:
   - `audio_capture_protocol.py` enforces frame bounds (max frame bytes, session rate limit, valid `pcm_s16le` alignment of even byte lengths).
   - `vad_manager.py` leverages Sarvam `saaras:v4` built-in streaming VAD (`high_vad_sensitivity`, silence thresholds) complemented by lightweight RMS energy detection on the client/server to detect user speech onset during TTS playback (triggering barge-in cleanly without waiting for network round-trips).
   - `audio_stream_manager.py` tracks an `active_response_id` per session (`asyncio.Task` handle). When `conversation.cancel` or valid speech barge-in arrives, the backend cancels the active LLM/TTS task immediately and stops queuing chunks for the old `response_id`.
3. **Client Playback & Interruption (`useAudioPlayback.js`)**:
   - For Sarvam TTS (`mp3` or `linear16` PCM):
     - If streaming `linear16` (PCM) or `mp3` via MediaSource / Web Audio API `AudioBufferSourceNode`, each chunk is tagged with `response_id` and `seq`.
     - Using Web Audio `AudioContext` scheduling (for `linear16`) or MediaSource Extensions / chunked `decodeAudioData` guarantees instant `stop()` on barge-in in `< 10 ms`. (Exact codec default `linear16` vs `mp3` over browser Web Audio will be benchmarked in Phase 5 for lowest gapless latency across Chrome/Safari/mobile).
   - For Web Speech API fallback (`nativeSpeechFallback.js`):
     - `window.speechSynthesis.cancel()` aborts playback immediately on barge-in.

---

## 5. AI Model Integration & Multilingual Engine

### 5.1 Provider Abstraction

- **`SpeechProviderInterface` (`backend/app/voice/providers/base.py`)**:
  - `async transcribe(audio_bytes, *, language_code, mode, sample_rate) -> TranscriptResult`
  - `async start_streaming_transcription(config) -> AsyncStreamingSTTSession`
  - `async synthesize(text, *, language_code, speaker, codec, sample_rate) -> AudioResult`
  - `async synthesize_stream(text, *, language_code, speaker, codec, sample_rate) -> AsyncIterator[bytes]`
  - `get_supported_languages() -> LanguageCapabilityRegistry`
- **`LLMInterface` (`backend/app/voice/brain/llm_interface.py`)**:
  - `async generate_stream(messages, tools, system_instruction, cancel_event) -> AsyncIterator[LLMChunk]`
  - Keeps Gemini (`google-genai`) cleanly decoupled from conversation orchestration.

### 5.2 Sarvam AI Models & Verified Language Matrix

Based on current official Sarvam AI documentation (`docs.sarvam.ai`) and `sarvamai` SDK capabilities (to be verified against the installed SDK in Phase 2):

| Language | BCP-47 | Sarvam STT (`saaras:v4`) | Sarvam Translation (`saaras:v4` translate) | Gemini LLM | Sarvam TTS (`bulbul:v4-flash`) | Native Fallback (`speechSynthesis`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Hindi** | `hi-IN` | Yes (`transcribe`, `codemix`, `translit`) | Yes | Yes | **Yes** | Secondary fallback if Sarvam fails |
| **English (India)** | `en-IN` | Yes | N/A | Yes | **Yes** | Secondary fallback if Sarvam fails |
| **Punjabi** | `pa-IN` | Yes | Yes | Yes | **Yes** | Secondary fallback if Sarvam fails |
| **Urdu** | `ur-IN` | Yes | Yes | Yes | **No** (not in Bulbul's 11 langs) | **Primary** (checks device voice; reports clearly if absent) |
| **Kashmiri** | `ks-IN` | Yes | Yes | Yes | **No** (not in Bulbul's 11 langs) | **Primary** (checks device voice; reports clearly if absent) |
| **Dogri** | `doi-IN` | Yes | Yes | Yes | **No** (not in Bulbul's 11 langs) | **Primary** (checks device voice; reports clearly if absent) |
| **Other 17 Indian Scheduled Langs** | `bn-IN`, `ta-IN`, `te-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `od-IN` | Yes (all 23 in `saaras:v4`) | Yes | Yes | **Yes** for those 8 (`bn`, `ta`, `te`, `gu`, `kn`, `ml`, `mr`, `od`) | Primary for remaining 9 (`as-IN`, `ne-IN`, `kok-IN`, `sd-IN`, `sa-IN`, `sat-IN`, `mni-IN`, `brx-IN`, `mai-IN`) |

**Strict Language & Fallback Rules (`language_manager.py` & `nativeSpeechFallback.js`):**
1. **Never assume STT == TTS support.** `language_manager.py` checks `tts_supported` independently from `stt_supported`.
2. **Code-Mixed Speech:** `saaras:v4` supports `mode="codemix"` and `mode="transcribe"`, preserving Hinglish/regional code-mixing naturally without forcing unnecessary translation into English.
3. **Language Preservation & Switching:** User can choose `"auto"` (follow detected spoken language) or pin a preferred response language (`language.change`). Product names (e.g., *Royal Khudrang Pashmina*), artisan names (*Ghulam Mohammad Wani*), GI codes (`GI-JK-PASH-8821`), INR prices (`₹48,500`), quantities, and dates are passed verbatim.
4. **Unsupported TTS Fallback (Dogri, Kashmiri, Urdu, etc.):**
   - Backend skips Sarvam TTS and sets `tts_mode = "native_fallback"` on `assistant.text`.
   - React inspects `window.speechSynthesis.getVoices()` for an exact BCP-47 match (`ur-IN`, `ks-IN`, `doi-IN`) or safe regional prefix (`ur` for Urdu; `ks` for Kashmiri; `doi` for Dogri).
   - **Never silently pronounce Dogri/Kashmiri/Urdu with an unrelated voice (such as `en-US` or `hi-IN`).** If no matching OS voice is installed, React keeps the full text visible in `TranscriptDisplay` and clearly notifies the user that spoken audio for that language is unavailable on their device.

### 5.3 Sarvam Keyterm Prompting & Speaker Configuration

- **Keyterm Prompting (`saaras:v4`)**: Up to 50 HunarLink craft/cluster domain terms (*HunarLink*, *Pashmina*, *Kani*, *Sozni*, *Jamawar*, *Papier-Mâché*, *Walnut*, *Kanihama*, *Anantnag*, *Budgam*, *Zadibal*, *GI Tag*, *Changthangi*, *Talim*) can be passed to reduce ASR errors on regional craft vocabulary.
- **Speaker Selection (`bulbul:v4-flash`)**: Configurable via backend config (`SARVAM_TTS_DEFAULT_SPEAKER` and per-language mapping), using verified `bulbul:v4-flash` persona IDs (such as `kavya_hi_conversational`, `simran_en_customer`, `shubh_enhi_ads`) validated against the installed SDK catalog in Phase 2.
- **Endpoints:** Live STT uses `AsyncSarvamAI.speech_to_text_streaming.connect(model="saaras:v4", ...)`; short/test STT uses REST `POST https://api.sarvam.ai/speech-to-text`; TTS proxies `POST https://api.sarvam.ai/text-to-speech/stream` (and `AsyncSarvamAI.text_to_speech_streaming.connect` for sentence-level LLM streaming) with header `api-subscription-key` kept strictly on the backend.

### 5.4 Google Gemini Conversation Brain (`backend/app/voice/brain/`)

- Uses the official `google-genai` SDK (`AsyncClient` / `client.aio`) already present in `hunarsathi-chatbot/requirements.txt`.
- Model hierarchy: Fast low-latency Flash/Flash-Lite primary model (configurable via `GEMINI_MODEL`, reusing `hunarsathi-chatbot`'s `ThinkingConfig(thinking_budget=0)` and circuit-breaker fallback ladder pattern).
- Uses native Gemini **function declarations (tool calling)** instead of regex-only routing whenever live product, order, seller, or wholesale data is needed.
- **Spoken Output Constraints (`prompt_manager.py` & `response_formatter.py`)**:
  - Polite, concise HunarLink shopping & artisan-support voice persona (1–3 short spoken sentences, no markdown asterisks/tables/code blocks read aloud, spell out/pause naturally around GI IDs and currency).
  - Never fabricates prices, stock, GI certificates, or order statuses; calls tools or explicitly states when data is unavailable.

---

## 6. Authentication Flow

### 6.1 Current vs. Production Auth Bridge

In the audited codebase:
- `assets/api-client.js` and `admin-portal/admin.js` send `Authorization: Bearer <access_token>` to `/api/v1` and refresh via `POST /api/v1/auth/refresh`.
- `frontend/src/context/AuthContext.jsx` stores `hunarlink_access_token` (`localStorage`) and `hunarlink_auth_user`. In the current client-only React mode (`frontend/src/services/api.js`), tokens are generated locally as `hl_client_jwt_*`.

### 6.2 Voice Gateway Authentication Architecture

```text
1. React client reads active JWT from AuthContext (or Admin token in admin context).
2. Client connects to WSS /api/v1/voice/ws and sends `session.start` (or Sec-WebSocket-Protocol / Authorization header on proxy).
3. FastAPI Voice Gateway verifies the token cryptographically:
   - Production mode: Verify JWT signature (HS256/RS256 using shared `JWT_SECRET_KEY` / public key with HunarLink FastAPI auth), check `exp`, extract authoritative `user_id`, `email`, and `roles` (`CUSTOMER`, `SELLER`, `WHOLESALE_BUYER`, `ADMIN`).
   - Guest / Unauthenticated browsing mode (explicitly scoped): If unauthenticated, session is restricted strictly to **read-only public tools** (product search, product details, policy Q&A, artisan public catalog). Any personal order, seller stats, or wholesale RFQ creation returns an authentication-required prompt.
   - Local Dev Bridge (explicitly gated by `VOICE_ALLOW_DEV_DEMO_AUTH=false` in production): Never trust raw client `user_id` payloads in production; demo-mode validation must be disabled when `ENVIRONMENT=production`.
4. Authoritative `SessionIdentity(user_id, roles, seller_id, verified)` is bound immutably to `session_id` in `session_store.py`.
```

**Critical Security Invariant:** Neither React client payloads (after handshake) nor Gemini tool-call arguments can override `user_id` or `roles`. Every tool invocation receives `SessionIdentity` from server session state.

---

## 7. Tool Execution Architecture

### 7.1 Security & Isolation Principles

1. **Zero Direct LLM-to-MySQL Access:** Gemini receives only structured JSON tool declarations and returns tool name + typed JSON arguments.
2. **Backend Gatekeeper (`permission_manager.py`):**
   - Validates user authentication state and role (`CUSTOMER`, `SELLER`, `WHOLESALE_BUYER`, `ADMIN`) against the tool's required role set.
   - Validates all arguments with Pydantic v2 (types, bounds, string lengths, positive IDs, enum values).
   - Enforces **resource ownership**:
     - `get_order_status(order_id)` checks `order.buyer_user_id == session.user_id` (or `ADMIN`).
     - `get_seller_stats()` / `get_seller_inventory()` / `get_seller_listings()` binds exclusively to `session.seller_id` derived from authenticated identity — never a seller ID passed by the LLM.
   - **Confirmation Gate:** Consequential/mutating tools (such as `create_wholesale_enquiry` / RFQ submission) require a two-step explicit confirmation (`requires_confirmation: true` -> user speaks/clicks confirm -> executes tool).
   - **Audit Logging:** Every tool attempt (allowed, denied, failed) is logged with `session_id`, `user_id`, `tool_name`, sanitized args, duration, and status (never logging PII secrets or tokens).

### 7.2 Tool Catalog Mapped to HunarLink Domain

| Domain | Tool Name | Required Auth / Role | HunarLink Backend Target (`service_adapter.py`) |
| :--- | :--- | :--- | :--- |
| **Customer (Public)** | `search_products`, `find_products_by_category`, `find_products_by_price_range`, `get_product_details`, `compare_products`, `find_artisan_products_by_region`, `explain_policies` | Public / Customer | `GET /api/v1/products`, product catalog service (or verified HunarLink catalog repository while `fastapi-ecommerce` is unpopulated) |
| **Customer (Auth)** | `check_order_status`, `track_shipment` | Authenticated `CUSTOMER` (ownership check) | `GET /api/v1/orders`, `GET /api/v1/orders/{order_id}` (5-stage HunarLink Escrow tracking) |
| **Artisan / Seller** | `get_seller_profile`, `get_seller_listings`, `get_seller_sales_stats`, `get_seller_order_stats`, `get_seller_inventory`, `explain_listing_procedures`, `get_seller_verification_status` | Authenticated `SELLER` (bound to `session.seller_id`) | Seller & GI verification services (`/admin/sellers`, `/admin/verifications/gi` domain model) |
| **Wholesale** | `search_wholesale_products`, `get_bulk_product_info`, `collect_wholesale_requirements`, `create_wholesale_enquiry` | Public for search; Authenticated + explicit confirmation for `create_wholesale_enquiry` | Wholesale listings & RFQ workflow (`WholesalePage.jsx` / `wholesale-portal` / `/admin/wholesale/listings`) |

### 7.3 Adapting to the Empty `fastapi-ecommerce/` Directory

Because `A:\AI agent\HunarLink website\fastapi-ecommerce` currently contains no code:
- `backend/app/voice/tools/service_adapter.py` will define clean async service protocols (`ProductService`, `OrderService`, `SellerService`, `WholesaleService`).
- Implementation adapters will support:
  1. **MySQL / E-Commerce Service Adapter (HTTP or internal FastAPI service call):** Connects cleanly to HunarLink's `/api/v1` MySQL-backed FastAPI services once deployed/populated.
  2. **Verified Catalog & Test-Fixture Adapter:** Backed by the verified HunarLink catalog (`frontend/src/data/products.js` + `hunarsathi-chatbot/knowledge_base.py` / seeded records) for isolated development and automated testing — without fabricating external database writes or bypassing permission checks.

---

## 8. Error-Handling Architecture

| Failure Mode | Detection | Recovery / User Experience |
| :--- | :--- | :--- |
| **Sarvam STT WS disconnect / timeout** | `websockets` closed / timeout | Bounded exponential backoff reconnect; if live WS fails mid-turn, fall back once to REST `/speech-to-text` on buffered turn audio, else emit recoverable `assistant.error`. |
| **Sarvam API 429 / 5xx / Invalid Key** | HTTP status / SDK exception | Typed `SarvamRateLimitError` / `SarvamAuthError`; retry transient 429/503 with jittered backoff (never retry 401/403); never expose key or stack trace to client. |
| **Empty or unintelligible transcript** | Empty text after VAD EOT | Skip LLM call; ask user gently in preferred language to repeat. |
| **Unsupported Sarvam TTS language (`doi-IN`, `ks-IN`, `ur-IN`)** | `language_manager` capability check | Do not call Sarvam TTS. Send `tts_mode="native_fallback"` with `assistant.text`. React uses Web Speech API `speechSynthesis` if matching voice exists; otherwise displays text with clear notice. |
| **Sarvam TTS failure on supported language** | HTTP/WS timeout or 5xx | Attempt React Web Speech API fallback for that BCP-47 tag if a matching voice exists; always render full text response regardless of audio outcome. |
| **Gemini timeout / 429 / 503** | Per-call timeout (`12s`–`15s`) + circuit breaker | Fail over across healthy Gemini models (reusing `hunarsathi-chatbot` cooldown pattern); if all fail, return safe domain fallback in user's preferred language. |
| **Tool validation / RBAC denial / execution failure** | `permission_manager` / adapter exception | Return structured error result to Gemini so the assistant explains the limitation politely without leaking internal errors or SQL details. |
| **Barge-in / stale audio chunks** | `conversation.cancel` or new speech turn | Cancel backend `asyncio.Task` + close/reset active TTS stream + client rejects any chunk where `chunk.response_id !== currentResponseId`. |
| **WebSocket drop / network blip** | Socket `onclose` / ping timeout | Client reconnects with exponential backoff (`1s -> 2s -> 4s -> max 15s`), re-sends `session.start` with `session_id` resume token if within TTL. |
| **Microphone permission denied** | `navigator.mediaDevices.getUserMedia` `NotAllowedError` | Display actionable UI prompt instructing user to allow mic access; keep text/chat usable without crashing. |

---

## 9. Deployment Architecture (AWS)

### 9.1 Topology

```text
Browser (React SPA on Amazon S3 + CloudFront, HTTPS/WSS)
  │
  ├── HTTPS REST ──▶ Amazon ALB (TLS 1.3 Termination)
  │                     ├──▶ HunarLink E-Commerce FastAPI (ECS Fargate / EC2) ──▶ Amazon RDS (MySQL)
  │                     └──▶ HunarLink Voice Gateway FastAPI (ECS Fargate / EC2, Uvicorn/Gunicorn)
  └── WSS /api/v1/voice/ws ──┘          │
                                        ├──▶ Amazon ElastiCache (Redis: Session Store + Rate Limits)
                                        ├──▶ Sarvam AI API (HTTPS / WSS: saaras:v4, bulbul:v4-flash)
                                        └──▶ Google Gemini API (HTTPS: google-genai)
```

### 9.2 Key Production Design Decisions

- **Stateless Horizontal Scaling via Redis:** Ephemeral conversation sessions and rate-limit buckets reside in Redis (with TTL retention) rather than process-local Python dicts, allowing multiple ECS tasks behind an Application Load Balancer (sticky WebSocket connections).
- **WebSocket Proxy Timeouts:** Configure ALB idle timeout (`>= 300s`, with client/server ping-pong every `20s`–`30s`) and Nginx `proxy_http_version 1.1`, `Upgrade`, `Connection "upgrade"`, and `proxy_read_timeout 3600s` (documented in detail in Phase 12).
- **Secrets Management:** `SARVAM_API_KEY`, `GEMINI_API_KEY`, `JWT_SECRET_KEY`, and MySQL credentials injected via AWS Secrets Manager / Parameter Store into task environment variables — never bundled into Vite (`VITE_*` must never hold AI keys).
- **Observability:** Structured JSON logs capturing per-stage latency (`audio_capture_ms`, `network_ms`, `stt_first_result_ms`, `stt_final_ms`, `llm_first_token_ms`, `tool_exec_ms`, `tts_first_audio_ms`, `total_turn_ms`) exported to CloudWatch Logs / Metrics.
- **Cost & Scaling Realism:** Voice inference cost is dominated by external Sarvam AI + Gemini API usage rather than GPU hosting; ECS Fargate handles WebSocket I/O concurrency efficiently at modest vCPU/RAM footprints without AWS Free Tier performance illusions.

---

## 10. Phased Integration Plan (Phases 2–12)

| Phase | Scope | Primary Deliverables | Exit Gate |
| :--- | :--- | :--- | :--- |
| **Phase 1 (Current)** | Repo audit & architecture | `docs/AI_ASSISTANT_ARCHITECTURE.md` | User approval + confirmation of target folder (`HunarLink website` vs `ai_voice_assistANT`) & backend adapter strategy |
| **Phase 2** | Sarvam AI SDK & provider layer | Install `sarvamai`, build `providers/sarvam/*`, `SpeechProviderInterface`, `SARVAM_API_CONFIGURATION.md` | Verified SDK calls/unit tests against official `saaras:v4` & `bulbul:v4-flash` contracts |
| **Phase 3** | Multilingual engine & fallback design | `language_manager.py` capability registry (`hi`, `doi`, `ks`, `ur`, `pa`, `en` + remaining scheduled langs) | Unit tests for language detection preservation, code-mix, and TTS fallback routing |
| **Phase 4** | Gemini conversation brain | `brain/*` (`LLMInterface`, `gemini_provider.py`, prompts, spoken formatter) | Multi-turn context & tool-call schema tests |
| **Phase 5** | Real-time audio & WS protocol | `audio/*`, `routes/ws_voice.py`, `schemas/events.py` (VAD, barge-in cancellation, `response_id` fencing) | WS protocol + cancellation tests |
| **Phase 6** | HunarLink tool execution layer | `tools/*` (`permission_manager.py`, customer/artisan/wholesale tools, `service_adapter.py`) | RBAC, ownership, validation & confirmation-gate tests |
| **Phase 7** | React voice assistant UI | `frontend/src/voice-assistant/*` (`AudioWorklet`, WS client, Web Speech API fallback, floating UI) | Browser mic permission, playback, barge-in & fallback tests |
| **Phase 8** | Conversation memory & privacy | `memory/*` (isolated bounded history, TTL retention, no raw audio storage) | Cross-session isolation & retention tests |
| **Phase 9** | Latency optimization & telemetry | `metrics_service.py`, reusable HTTP/2/WS clients, streaming pipelining | End-to-end stage latency metrics verified |
| **Phase 10** | Security & resilience hardening | `VOICE_ASSISTANT_SECURITY.md`, rate limiting, input sanitization, CORS/WSS hardening | Security & failure-injection tests |
| **Phase 11** | Comprehensive test suite & report | `tests/*`, `VOICE_ASSISTANT_TEST_REPORT.md` | Passing speech, TTS/fallback, and functional suites |
| **Phase 12** | AWS deployment packaging | Docker/ASGI deployment configs, Nginx/ALB WS config, `AWS_VOICE_ASSISTANT_DEPLOYMENT.md` | Config validation & health-check verification (no paid AWS resources created without approval) |
