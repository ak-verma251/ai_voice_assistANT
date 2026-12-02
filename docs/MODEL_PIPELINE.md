# HunarLink Real-Time Multilingual AI Voice Assistant — Model Working Pipeline

**Document Scope:** Complete runtime data flow across Speech-to-Text (STT), Language Disambiguation, Gemini Conversation Brain, RBAC Tools, Multi-Engine Text-to-Speech (TTS), Web Audio Playback, and `.env` Model Configuration.  
**Active Workspace:** `a:\AI agent\ai_voice_assistANT`

---

## 1. End-to-End Working Pipeline

![HunarLink Multilingual AI Voice Model Pipeline](./model_pipeline.svg)

```text
1. Browser Mic Capture (useAudioCapture)
   │  16 kHz mono Int16 PCM, 80 ms chunks, hlva_v1 binary frames, Barge-In RMS >= 0.065
   ▼
2. FastAPI WebSocket Gateway (/api/v1/voice/ws) & REST Proxy (/api/v1/voice/*)
   │  JWT Auth & session_id / response_id tracking
   ▼
3. VAD & Barge-In Manager (VADManager, rms_speech_threshold=1500.0)
   │  Interrupts active LLM/TTS immediately on user speech onset
   ▼
4. Sarvam STT (saaras:v4, streaming WS + REST WAV fallback on 4.0s timeout)
   │  23 Indian languages, codemix (non-English) / transcribe (en-IN)
   ▼
5. LanguageManager.detect_spoken_language & Turn Resolution
   │  Auto disambiguation: hi-IN + Dogri markers -> doi-IN | ur-IN + Kashmiri markers -> ks-IN
   ▼
6. Gemini Conversation Brain (GEMINI_MODEL -> GEMINI_FALLBACK_MODELS)
   │  Streaming tokens + circuit-breaker failover <-> 21 RBAC HunarLink tools (max 3 rounds)
   ▼
7. ResponseFormatter (display markdown vs spoken-safe prose; preserves ₹, GI IDs, dates)
   ▼
8. Multi-Engine TTS Strategy Router (resolve_tts_plan)
   ├── Sarvam Bulbul TTS (bulbul:v4-flash) ......... 11 supported langs (hi-IN, pa-IN, en-IN, ...) [MP3/PCM 22.05 kHz]
   ├── Dogri Local ONNX (sherpa-onnx mms-dgo) ........ doi-IN (NFD Nukta + Lexicon Norm)           [PCM16 16 kHz / WAV]
   ├── Kashmiri Matcha-TTS (GAASH-Lab Space SSE) ..... ks-IN (Perso-Arabic + ₹ Norm)               [PCM16 22.05 kHz / WAV]
   ├── Urdu Edge Neural (ur-IN-GulNeural) ............ ur-IN                                       [MP3 24 kHz]
   └── Native Browser Fallback (speechSynthesis) ..... Remaining 9 scheduled langs / offline fallback
   ▼
9. Web Audio Playback (useAudioPlayback)
      PCM16 serialized queue (linear16) + AudioContext decodeAudioData / Blob fallback + instant barge-in stop
```

---

## 2. Stage-by-Stage Runtime Architecture

### Stage 1–2: Microphone Capture & WebSocket Audio Transport
- **Client Capture:** [useAudioCapture.js](file:///a:/AI%20agent/ai_voice_assistANT/frontend/src/voice-assistant/hooks/useAudioCapture.js) captures microphone audio, resamples from browser hardware sample rate (`44.1/48 kHz`) to `16000 Hz` mono `Int16` PCM (`80 ms` = `1280` samples = `2560` PCM bytes per chunk), and checks optimistic client barge-in RMS (`>= 0.065` across `3` consecutive frames in [voiceConfig.js](file:///a:/AI%20agent/ai_voice_assistANT/frontend/src/voice-assistant/config/voiceConfig.js)).
- **Binary Frame Wire Format (`hlva_v1`):** [audio_capture_protocol.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/audio/audio_capture_protocol.py) and [audioProcessor.js](file:///a:/AI%20agent/ai_voice_assistANT/frontend/src/voice-assistant/services/audioProcessor.js) pack a 16-byte little-endian header (`<4sBBHII`: magic `HLVA`, version `1`, codec `1` = `pcm_s16le`, flags, `seq`, `sample_rate`) followed by raw mono PCM16 bytes (`audio_max_frame_bytes=32768`, `audio_max_turn_bytes=1920000`).
- **Gateway Entrypoints:**
  - WebSocket full-duplex gateway: `WS /api/v1/voice/ws` ([ws_voice.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/routes/ws_voice.py))
  - REST health, languages, STT & TTS proxy: `/api/v1/voice/*` ([rest_voice.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/routes/rest_voice.py))

### Stage 3–4: VAD, Barge-In & Speech Recognition (`SARVAM_STT_MODEL`)
- **VAD & Interruption:** [VADManager](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/audio/vad_manager.py) computes per-frame PCM16 RMS (`vad_rms_speech_threshold=1500.0`). Consecutive speech frames while `is_assistant_speaking` is active immediately cancel the active LLM/TTS task (`cancel_active_response(reason="barge_in")`) and emit `assistant.interrupted`.
- **Streaming & Fallback STT:**
  - Primary: [SarvamStreamingSTTSession](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/providers/sarvam/streaming.py) opens `wss://api.sarvam.ai/speech-to-text-realtime/ws` using `SARVAM_STT_MODEL` (`saaras:v4`), streaming chunks <= `16,000` bytes with HunarLink domain `keyterms`.
  - Mode selection: `LanguageManager.select_stt_mode` uses `STTMode.CODEMIX` for non-English sessions and `STTMode.TRANSCRIBE` for `en-IN` so Indic + English code-mixed queries stay natural without forced translation.
  - Fallback: If streaming STT does not emit `transcript.final` within `4.0s` of `audio.end` (or fails to connect), [VoiceSessionHandler._finalize_turn](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/audio/audio_stream_manager.py#L544-L635) wraps buffered PCM in WAV and calls REST [SarvamSpeechToText.transcribe](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/providers/sarvam/speech_to_text.py).

### Stage 5: Multilingual Language Detection & Disambiguation
Implemented in [language_manager.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/services/language_manager.py):
1. **Explicit Language Switch Guard:** Detects verbal requests (`"डोगरी विच दस्सो"`, `"کٲشُر منٛز بولیو"`, `"Reply in Urdu"`) while ignoring craft-noun phrases like `"talk about Kashmiri crafts"`.
2. **Same-Script Regional Disambiguation (`Auto` Mode Fix):**
   - When STT detects `hi-IN` (Devanagari) and unambiguous Dogri lexical markers (`_DOGRI_DEVANAGARI_RE`: `तुस`, `तुसां`, `तुहाड़ा`, `तुगी`, `मिगी`, `किन्ने`, `केह्`, `केह्ड़ी`, `मुल्ल`, `आक्खो`, `दस्सो`, `दस्सेआ`, `हुण`, `ऐह्`, `एह्`, `अज्ज`, `खरा`, `माड़ा`, `ऐ`, `साढ़ा`) match, `detect_spoken_language` upgrades `detected_language` to `doi-IN` (`source="stt+script"`).
   - When STT detects `ur-IN` (Perso-Arabic) and Kashmiri Unicode/lexical markers (`_KASHMIRI_PERSO_CHARS_RE` or `_KASHMIRI_PERSO_LEXICAL_RE`) match, it upgrades to `ks-IN` (`source="stt+script"`).
   - When STT does not return a language, script analysis classifies Gurmukhi (`pa-IN`), Perso-Arabic (`ks-IN`/`ur-IN`), Devanagari (`doi-IN`/`hi-IN`), and Romanized regional cues (`_infer_roman_focus_language`).
3. **Code-Mix & Entity Integrity:** Excludes GI IDs (`GI-JK-*`) and Order IDs (`HL-ORD-*`) from false code-mix detection and validates entity preservation (`₹` prices, GI tags, order IDs, quantities, dates) after LLM generation.

### Stage 6–8: Conversation Brain (`GEMINI_MODEL`), Tools & Response Formatting
- **Gemini Client & Automatic Failover:** [GeminiProvider](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/brain/gemini_provider.py) uses `google-genai` async streaming with `ThinkingConfig(thinking_budget=0)` for supported Flash/Hydrogen models and iterates through `settings.get_gemini_fallback_list()` (`GEMINI_MODEL` + `GEMINI_FALLBACK_MODELS`). If a model returns `429` or `503`, it enters cooldown (`gemini_model_cooldown_sec=300.0`) and fails over immediately to the next healthy model.
- **Orchestration & RBAC Tools:** [ConversationManager](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/brain/conversation_manager.py) builds language-enforced instructions via [PromptManager](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/brain/prompt_manager.py), executes structured function calls through [tool_registry.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/tools/tool_registry.py) and `PermissionManager` (up to `brain_max_tool_rounds=3`), tracks active entities (`last_product_id`, `last_order_id`, etc.) in sliding-window memory ([context_manager.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/brain/context_manager.py)), and purges raw audio (zero audio persisted in [retention_manager.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/memory/retention_manager.py)).
- **Dual Display/Speech Formatting:** [ResponseFormatter](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/brain/response_formatter.py) strips markdown links/bullets/headings/backticks cleanly while keeping exact prices, GI IDs, and punctuation boundaries for TTS.

### Stage 9–11: Multi-Engine TTS Pipeline & Web Audio Playback

| Language Group | Language Codes | Routing Strategy | Model / Engine | Normalizer / Audio Output | Implementation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Kashmiri** | `ks-IN` | `GATEWAY_FALLBACK` (`tts_mode="gateway_fallback"`) | `KASHMIRI_TTS_MODEL_NAME` (`GAASH-Lab/Matcha-TTS-Kashmiri-Demo` via Gradio SSE) | `normalize_kashmiri_tts_text`: `₹` -> `رۄپیہِ`, maps `ٲ`/`ۆ`/`ي`/`ك`/`۔`; streams sentence WAV -> `linear16` `22050 Hz` (WS) or `wav` (REST) | [regional_tts.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/providers/regional_tts.py) |
| **Urdu** | `ur-IN` | `GATEWAY_FALLBACK` (`tts_mode="gateway_fallback"`) | `edge-tts` (`EDGE_TTS_URDU_VOICE`, default `ur-IN-GulNeural`) | Native Perso-Arabic prose; streams `mp3` @ `24000 Hz` | [regional_tts.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/providers/regional_tts.py) |
| **Dogri** | `doi-IN` | `GATEWAY_FALLBACK` (`tts_mode="gateway_fallback"`) | Local `sherpa-onnx` VITS ONNX (`models/tts/mms-dgo`) | `normalize_dogri_tts_text`: expands `₹`, integers, decimals & hyphen codes; applies NFD for nukta chars (`ड़`/`ज़`/`फ़`); maps English terms/syllables; streams `linear16` @ `16000 Hz` | [regional_tts.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/providers/regional_tts.py) |
| **Punjabi, Hindi, English + 8 Scheduled** | `pa-IN`, `hi-IN`, `en-IN`, `bn-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `od-IN`, `ta-IN`, `te-IN` | `SARVAM_TTS` (`tts_mode="sarvam"`) | `SARVAM_TTS_MODEL` (`bulbul:v4-flash`) + `.env` / UI speakers | HTTP stream (`POST /text-to-speech/stream`, REST fallback on failure) in `mp3` / `linear16` @ `22050 Hz` | [text_to_speech.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/providers/sarvam/text_to_speech.py) |
| **Remaining 9 Scheduled + Offline Failure** | `as-IN`, `ne-IN`, `kok-IN`, `sd-IN`, `sa-IN`, `sat-IN`, `mni-IN`, `brx-IN`, `mai-IN` | `NATIVE_FALLBACK` (`tts_mode="native_fallback"`) | Browser `window.speechSynthesis` | Strict same-language voice matching (never substitutes Hindi/English); emits recoverable notice if no OS voice exists | [nativeSpeechFallback.js](file:///a:/AI%20agent/ai_voice_assistANT/frontend/src/voice-assistant/services/nativeSpeechFallback.js) |

**Frontend Playback ([useAudioPlayback.js](file:///a:/AI%20agent/ai_voice_assistANT/frontend/src/voice-assistant/hooks/useAudioPlayback.js)):**
- Unlocks Web `AudioContext` synchronously inside user click handlers (`Start Conversation`, `Send Turn`, `Reconnect`).
- Serializes `linear16` PCM16 chunks through `pcmQueuePromiseRef` with byte-parity alignment (`alignPcm16Chunk`) and schedules contiguous `AudioBufferSourceNode` buffers at each chunk's advertised `sample_rate` (`16000` for Dogri, `22050` for Kashmiri/Sarvam).
- Merges encoded formats (`mp3`, `wav`, `opus`, `aac`, `flac`) and decodes via `AudioContext.decodeAudioData` with HTML5 `<audio>` Blob fallback, fencing every chunk against `playbackEpochRef` and `activeResponseIdRef`.

---

## 3. `.env` Model Configuration Map

All runtime model names and voice defaults are loaded centrally by `VoiceSettings` ([config.py](file:///a:/AI%20agent/ai_voice_assistANT/backend/app/voice/config.py)) from [.env](file:///a:/AI%20agent/ai_voice_assistANT/.env) (template in [.env.example](file:///a:/AI%20agent/ai_voice_assistANT/.env.example)):

```ini
# LLM Brain
GEMINI_MODEL=gemini-4-hydrogen
GEMINI_FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-3.5-flash,gemini-3.6-flash,gemini-3.7-flash,gemini-3.8-flash,gemini-3.1-flash-lite,gemini-2.5-flash,gemini-2.5-flash-lite

# Sarvam STT & TTS
SARVAM_STT_MODEL=saaras:v4
SARVAM_TTS_MODEL=bulbul:v4-flash
SARVAM_TTS_DEFAULT_SPEAKER=kavya_hi_conversational
SARVAM_TTS_HINDI_SPEAKER=kavya_hi_conversational
SARVAM_TTS_ENGLISH_SPEAKER=simran_en_customer
SARVAM_TTS_PUNJABI_SPEAKER=anand_pa_conversation

# Regional TTS Engines (Dogri / Urdu / Kashmiri)
ENABLE_REGIONAL_TTS_FALLBACK=true
REGIONAL_TTS_MODELS_DIR=./models/tts
DOGRI_TTS_MODEL_NAME=mms-dgo
DOGRI_TTS_MODEL_FILE=model.onnx
DOGRI_TTS_TOKENS_FILE=tokens.txt
DOGRI_TTS_VOICE_NAME=mms-dgo-vits
DOGRI_TTS_SPEED=1.12
DOGRI_TTS_NUM_THREADS=6
EDGE_TTS_URDU_VOICE=ur-IN-GulNeural
KASHMIRI_TTS_ENABLED=true
KASHMIRI_TTS_MODEL_NAME=GAASH-Lab/Matcha-TTS-Kashmiri-Demo
KASHMIRI_TTS_SPACE_URL=https://gaash-lab-matcha-tts-kashmiri-demo.hf.space
KASHMIRI_TTS_DEFAULT_VOICE=Female
KASHMIRI_TTS_QUALITY=Low (fast)
KASHMIRI_TTS_TIMEOUT_SEC=25.0
```

---

## 4. Starter Commands & Health Inspection

- Start full stack (Backend `:8000` + Frontend `:5173`): [start-all.cmd](file:///a:/AI%20agent/ai_voice_assistANT/start-all.cmd)
- Start backend only: [start-backend.cmd](file:///a:/AI%20agent/ai_voice_assistANT/start-backend.cmd)
- Start frontend only: [start-frontend.cmd](file:///a:/AI%20agent/ai_voice_assistANT/start-frontend.cmd)
- Inspect live configured models & warmup status: `GET http://127.0.0.1:8000/api/v1/voice/health` and `GET http://127.0.0.1:8000/api/v1/voice/languages`
