# Sarvam AI API Configuration & SDK Verification Reference

**SDK Package:** `sarvamai==0.1.50` (Python `>=3.8`, installed in `.venv`)  
**Authentication Header:** `api-subscription-key: <SARVAM_API_KEY>` (never sent to React / browser)  
**Verified Against:** Installed `sarvamai` `0.1.50` SDK definitions and `docs.sarvam.ai`

---

## 1. Environment Variables (`.env`)

All credentials are loaded strictly on the backend via `VoiceSettings` (`backend/app/voice/config.py`) using Pydantic `SecretStr` so keys are masked in logs and object representations:

```env
SARVAM_API_KEY=
GEMINI_API_KEY=

SARVAM_STT_MODEL=saaras:v4
SARVAM_STT_DEFAULT_MODE=transcribe
SARVAM_STT_SAMPLE_RATE=16000
SARVAM_STT_STREAM_TYPE=balanced
SARVAM_STT_ENABLE_KEYTERMS=true

SARVAM_TTS_MODEL=bulbul:v4-flash
SARVAM_TTS_DEFAULT_SPEAKER=kavya_hi_conversational
SARVAM_TTS_DEFAULT_CODEC=mp3
SARVAM_TTS_DEFAULT_BITRATE=128k
SARVAM_TTS_SAMPLE_RATE=22050
SARVAM_TTS_ENABLE_PREPROCESSING=true

SARVAM_REST_TIMEOUT_SEC=15.0
SARVAM_STREAM_CONNECT_TIMEOUT_SEC=10.0
SARVAM_MAX_RETRIES=2
SARVAM_RETRY_BASE_DELAY_SEC=0.5
```

---

## 2. Speech-to-Text (`saaras:v4`)

### 2.1 Live Conversations — Realtime Streaming WebSocket (Preferred)

- **Endpoint:** `wss://api.sarvam.ai/speech-to-text-realtime/ws`
- **SDK Method:** `AsyncSarvamAI.speech_to_text_realtime_streaming.connect(...)`
- **Implementation:** `backend/app/voice/providers/sarvam/streaming.py` (`SarvamStreamingSTTSession`)
- **Verified Parameters:**
  - `model`: `"saaras:v4"`
  - `language_code`: `"auto"` (adaptive automatic language detection) or one of the 23 supported BCP-47 codes
  - `mode`: `"transcribe"` | `"translate"` | `"verbatim"` | `"translit"` | `"codemix"` (applied to `transcript.final`; `transcript.partial` streams source transcription)
  - `stream_type`: `"fast"` | `"balanced"` (default) | `"simulated"`
  - `endpointing`: `"vad"` (default) | `"manual"`
  - `encoding`: `"linear16"` (mono 16-bit PCM), `"linear32"`, `"mulaw"`, `"alaw"`
  - `sample_rate`: `"16000"` or `"8000"` (string query parameter; mismatched rates close with code `4000`)
  - `keyterms`: JSON-encoded array string of up to 50 terms, <= 64 chars each (`saaras:v4` only)
- **Wire Behavior & Limits:**
  - Audio chunks are sent incrementally via `RealtimeAudioInput(audio=<base64_pcm>)` (`{"event": "audio_input", "audio": "..."}`).
  - `SarvamStreamingSTTSession.send_audio_chunk()` automatically chunks payloads to `<= 16,000` raw bytes per frame (the documented cap in `stream_type="fast"`).
  - Supports mid-stream reconfiguration via `RealtimeConfigUpdate` (`language_code`, `mode`, `prompt`) at utterance boundaries.
  - Emits normalized `transcript.partial`, `transcript.final`, `vad.start`, `vad.end`, `session.begin`, `session.end`, and `error` events.

### 2.2 Short Recordings & Testing — REST API

- **Endpoint:** `POST https://api.sarvam.ai/speech-to-text`
- **SDK Method:** `AsyncSarvamAI.speech_to_text.transcribe(...)`
- **Implementation:** `backend/app/voice/providers/sarvam/speech_to_text.py` (`SarvamSpeechToText`)
- **Verified Parameters:**
  - `model`: `"saaras:v4"`
  - `mode`: `"transcribe"` | `"translate"` | `"verbatim"` | `"translit"` | `"codemix"`
  - `language_code`: `"unknown"` (auto-detect) or BCP-47 code
  - `input_audio_codec`: `"wav"`, `"mp3"`, `"ogg"`, `"opus"`, `"webm"`, `"flac"`, `"aac"`, `"pcm_s16le"`, `"pcm_l16"`, `"pcm_raw"`, etc. (PCM files require 16 kHz)
  - `keyterms`: `List[str]` (up to 50 terms, <= 64 chars each)
  - `timestamp_granularity`: `"segment"` or `"word"` (`word` timestamps on `saaras:v4` are supported for `transcribe`, `codemix`, `verbatim`, `translit`, not `translate`)

### 2.3 Verified SDK Quirks & Limitations (STT)

1. **Odia Language Code Difference:** `/speech-to-text` (REST) and `/speech-to-text/ws` accept `"od-IN"`, whereas `/speech-to-text-realtime/ws` expects `"or-IN"`. `language_config.py` transparently translates between canonical `"od-IN"` and `"or-IN"` so callers never see the inconsistency.
2. **Auto-Detection Keyword Difference:** REST `/speech-to-text` uses `"unknown"`, whereas `/speech-to-text-realtime/ws` uses `"auto"`. `to_sarvam_stt_language_code()` handles both automatically.
3. **`/speech-to-text-translate` REST Endpoint:** Does **not** support `saaras:v4` (per SDK docstring, `saaras:v4` translation uses `POST /speech-to-text` with `mode="translate"`). Our implementation routes all 5 modes—including `translate`—through `saaras:v4`.
4. **Realtime Streaming Frame Encoding:** `sarvamai==0.1.50` `RealtimeAudioInput` transmits base64-encoded mono PCM inside JSON `audio_input` messages (not raw unframed WebSocket binary frames), and does not support MP3/Opus/WebM over the streaming STT WebSocket.

---

## 3. Text-to-Speech (`bulbul:v4-flash`)

### 3.1 HTTP Progressive Streaming Endpoint (Server Proxy)

- **Endpoint:** `POST https://api.sarvam.ai/text-to-speech/stream`
- **Header:** `api-subscription-key: <SARVAM_API_KEY>`
- **SDK Method:** `AsyncSarvamAI.text_to_speech.convert_stream(...)`
- **Implementation:** `backend/app/voice/providers/sarvam/text_to_speech.py` (`SarvamTextToSpeech.synthesize_stream`)
- **Verified Parameters:**
  - `model`: `"bulbul:v4-flash"`
  - `text`: 1 to 3,500 characters (code-mixed and native-script supported)
  - `language_code`: Required BCP-47 code (one of the 11 supported languages)
  - `speaker`: Explicit lowercase persona ID (`<name>_<lang>_<style>`); legacy `bulbul:v3` single-word names (e.g., `"shubh"`) are invalid for `bulbul:v4-flash` and rejected locally before calling Sarvam
  - `output_audio_codec`: `"mp3"` (default), `"linear16"`, `"mulaw"`, `"alaw"`, `"opus"`, `"flac"`, `"aac"`, `"wav"`
  - `output_audio_bitrate`: `"32k"`, `"64k"`, `"96k"`, `"128k"` (default), `"192k"`
  - `speech_sample_rate`: `8000`, `16000`, `22050` (default), `24000` Hz (`opus` rejects `22050`)
  - `pace`: `0.5` to `2.0` (default `1.0`)
  - `pitch`: `-0.5` to `0.5` (default `0.0`)
  - `loudness`: `0.1` to `2.5` (default `1.0`)
  - `temperature`: `0.01` to `1.0` (default `0.6`)
  - `enable_preprocessing`: `bool` (normalizes numbers, dates, and mixed English text)

### 3.2 REST & WebSocket TTS Interfaces

- **Non-streaming REST:** `POST https://api.sarvam.ai/text-to-speech` (`sdk.text_to_speech.convert`, max 2,500 chars, supports `8000`–`48000` Hz, returns base64 JSON `audios`).
- **Bidirectional WebSocket TTS:** `wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v4-flash` (`sdk.text_to_speech_streaming.connect`, exposed via `SarvamTextToSpeech.connect_ws_stream()` for Phase 5 progressive LLM-to-audio streaming).

### 3.3 Supported Languages & Verified Speaker Personas

**Supported by `bulbul:v4-flash` (11 languages only):**
`hi-IN`, `en-IN`, `pa-IN`, `bn-IN`, `gu-IN`, `kn-IN`, `ml-IN`, `mr-IN`, `od-IN`, `ta-IN`, `te-IN`.

**Priority Language Support Matrix:**

| Language | Code | `saaras:v4` STT | `bulbul:v4-flash` TTS | Default Verified Speaker / Fallback |
| :--- | :--- | :--- | :--- | :--- |
| Hindi | `hi-IN` | Yes | Yes | `kavya_hi_conversational` |
| English (India) | `en-IN` | Yes | Yes | `simran_en_customer` |
| Punjabi | `pa-IN` | Yes | Yes | `anand_pa_conversation` |
| Urdu | `ur-IN` | Yes | **No** | Raises `SarvamUnsupportedLanguageError` -> Web Speech API fallback |
| Kashmiri | `ks-IN` | Yes | **No** | Raises `SarvamUnsupportedLanguageError` -> Web Speech API fallback |
| Dogri | `doi-IN` | Yes | **No** | Raises `SarvamUnsupportedLanguageError` -> Web Speech API fallback |

**SDK Limitation Note on `ml-IN` & `od-IN` Personas:** In `sarvamai==0.1.50` (`sarvamai/types/text_to_speech_speaker.py`), explicit language-tagged speaker IDs exist for `bn`, `en`, `enhi`, `gu`, `hi`, `kn`, `mr`, `pa`, `ta`, and `te`, while no `*_ml_*` or `*_od_*` persona literals are listed. Per Sarvam documentation, any `bulbul:v4-flash` persona works across all 11 supported languages, so `language_config.py` defaults `ml-IN` and `od-IN` to the official `bulbul:v4-flash` default `shubh_enhi_ads` unless overridden.

---

## 4. Provider Abstraction (`SpeechProviderInterface`)

All assistant layers depend solely on `SpeechProviderInterface` (`backend/app/voice/providers/base.py`) rather than Sarvam-specific classes:

- `transcribe(...) -> TranscriptResult`
- `start_streaming_transcription(config) -> StreamingSTTSession`
- `synthesize(...) -> SynthesisResult`
- `synthesize_stream(...) -> AsyncIterator[bytes]`
- `get_supported_languages() -> ProviderCapabilities`
