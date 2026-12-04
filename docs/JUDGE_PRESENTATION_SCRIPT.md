# HunarSathi — Judge Technical Presentation Script

**Project:** HunarLink Real-Time Multilingual AI Voice Assistant (`HunarSathi`)  
**Target Duration:** 4.5 Minutes (Technical Pitch) + 1 Minute Live Demo + Q&A Prep  
**Style:** Confident, engineering-led, spoken naturally with stage & slide cues.

---

## Slide / Stage Roadmap

| Segment | Timing | Core Judge Takeaway |
| :--- | :--- | :--- |
| **1. Problem & Engineering Gap** | `0:00 – 0:40` | Why generic voice AI fails for Jammu and Kashmir commerce (unsupported TTS languages, same-script STT confusion, hallucination risk) |
| **2. Full-Duplex Audio & Barge-In** | `0:40 – 1:25` | Custom 16-byte `hlva_v1` binary PCM16 framing over WebSockets + dual client/server VAD with instant epoch-fenced barge-in |
| **3. Multilingual Engine & 4-Tier TTS Router** | `1:25 – 2:20` | Auto-mode Dogri/Kashmiri disambiguation + honest 4-tier hybrid TTS routing across all 23 scheduled languages |
| **4. Latency Optimization Case Study** | `2:20 – 3:05` | How we engineered Dogri local ONNX TTS from `RTF 0.759` (~18.2s) down to `RTF 0.282` (`1114 ms` first audio chunk) |
| **5. Resilient Brain, 21 RBAC Tools & Guardrails** | `3:05 – 4:10` | Provider-agnostic LLM failover, zero LLM-to-SQL firewall, entity integrity, privacy purge, and non-disclosure guardrails |
| **6. Live Demo & Closing Metrics** | `4:10 – 4:45` | Verified `62` backend + `13` frontend automated tests + live voice showcase |

---

## Spoken Script (Read Verbatim or Adapt)

### 0:00 – 0:40 | Opening: The Real Engineering Challenge
> **[SHOW: Title Slide + Pipeline Overview SVG (`docs/model_pipeline.svg`)]**
>
> "Good morning, respected judges. Today we are presenting **HunarSathi**, the real-time multilingual AI voice assistant built for **HunarLink**, an authentic handicrafts marketplace connecting artisans and buyers across **Jammu and Kashmir**.
>
> When we started building a voice assistant for Jammu and Kashmir, we hit three hard systems problems that standard off-the-shelf chatbot wrappers fail to solve:
>
> **First**, commercial Indian TTS APIs — including Sarvam's `bulbul:v4-flash` — only synthesize **11** Indian languages. They do **not** natively support **Dogri**, **Kashmiri**, or **Urdu**. If a Dogri weaver or Kashmiri artisan speaks to the assistant, standard voice gateways either fall back silently to a mismatched Hindi voice or fail completely.
>
> **Second**, in `Auto` language detection mode, speech recognition frequently tags Devanagari Dogri as Hindi and Perso-Arabic Kashmiri as Urdu.
>
> **And third**, in e-commerce with high-value crafts and B2B wholesale orders, an LLM can never hallucinate a price, leak internal system details, or bypass buyer/seller authorization.
>
> So we engineered a full-duplex, production-grade voice gateway from the microphone wire format up."

---

### 0:40 – 1:25 | Stage 1–2: Real-Time Audio Transport & Zero-Lag Barge-In
> **[SHOW: WebSocket Binary Wire Protocol & VAD Barge-In]**
>
> "Let's trace a voice turn millisecond by millisecond:
>
> In the browser, our custom `AudioWorklet` in `audioProcessor.js` captures microphone input at native `44.1` or `48 kHz`, resamples it in real time to **16 kHz mono Int16 PCM**, and packs **80-millisecond frames** — `2,560` bytes each — behind a **16-byte little-endian binary header** we designed, called `hlva_v1`.
>
> Why binary framing instead of JSON Base64? Because Base64 adds roughly 33% bandwidth overhead and JSON parse allocations every 80 milliseconds. With `hlva_v1`, each frame carries a 4-byte `"HLVA"` magic signature, version, codec ID, sequence counter, and sample rate — validated strictly on the FastAPI WebSocket gateway `/api/v1/voice/ws`.
>
> For natural human conversation, users must be able to interrupt mid-sentence — **barge-in**. We implemented two-tier RMS Voice Activity Detection:
> - **Optimistically on the client**, `3` consecutive speech frames with RMS `>= 0.065` immediately flush Web Audio `AudioBufferSourceNode` playback.
> - **Authoritatively on the server**, `VADManager` monitors `compute_pcm16_rms` against `rms_speech_threshold = 1500.0` and triggers an `asyncio.Event` cancellation across both the streaming LLM task and the active TTS worker.
>
> Every audio chunk is fenced with both a `response_id` and a monotonic client `playbackEpochRef`, making stale audio bleed after an interruption mathematically impossible."

---

### 1:25 – 2:20 | Stage 3–4: Multilingual Intelligence & 4-Tier Hybrid TTS Router
> **[SHOW: `LanguageManager` Disambiguation + 4-Tier TTS Matrix]**
>
> "Next is Speech Recognition and Language Intelligence:
>
> We stream audio frames over WebSocket to Sarvam `saaras:v4` biased with up to 50 HunarLink domain keyterms — words like `Pashmina`, `Basohli`, `Kani`, `Changthangi`, and `HunarLink`. For Indian regional turns we select `CODEMIX` mode so Hinglish and regional mixes transcribe naturally without forced translation; if streaming ever stalls past **4.0 seconds** after `audio.end`, the gateway seamlessly wraps the turn buffer in WAV and falls back to REST transcription. And to handle Sarvam's 60-second idle WebSocket timeout transparently, an idle watchdog quietly closes paused streams and re-opens cleanly when speech resumes.
>
> Once transcript text arrives, our `LanguageManager` solves the **same-script ambiguity problem**:
> - If STT returns `hi-IN` in `Auto` mode, our regex/lexical analyzer inspects unmistakable Dogri markers like `तुस`, `तुहाड़ा`, `किन्ने`, `मुल्ल`, `दस्सो` and upgrades the turn to **`doi-IN`**.
> - Similarly, if STT returns `ur-IN`, Perso-Arabic Kashmiri markers like `چھُ`, `کٲشُر`, or `تُہؠ` upgrade the turn to **`ks-IN`**.
>
> Then our capability router selects the right voice engine across **23 Indian languages** — honestly, without ever mis-speaking with an unrelated language's voice:
> 1. **Sarvam `bulbul:v4-flash`** handles **11** supported languages including Hindi, Punjabi, and English (`22.05 kHz`).
> 2. **Dogri (`doi-IN`)** runs **100% locally in-process** on CPU via **`sherpa-onnx` (`mms-dgo` VITS ONNX)** at `16 kHz`.
> 3. **Kashmiri (`ks-IN`)** routes to **Matcha Neural TTS (`GAASH-Lab/Matcha-TTS-Kashmiri-Demo`)** over Gradio Server-Sent Events at `22.05 kHz` with Unicode/currency normalization.
> 4. **Urdu (`ur-IN`)** streams via Neural `edge-tts` (`ur-IN-GulNeural`, `24 kHz`), and the remaining **9** scheduled languages use strict same-language browser `speechSynthesis` matching."

---

### 2:20 – 3:05 | Engineering Deep Dive: Fixing Dogri Latency (`RTF 0.759` -> `0.282`)
> **[SHOW: Before vs After Dogri Benchmark Metrics]**
>
> "One of our biggest technical wins was optimizing local **Dogri TTS latency and clarity**.
>
> Initially, running `mms-dgo` ONNX lazily took `1.33` to `1.64 seconds` just to load the model on the first turn — blocking the async event loop — and with 2 CPU threads and sequential LLM-then-TTS execution, a multi-sentence reply took over **18 seconds** at a real-time factor of **0.759**. Plus, Devanagari nukta characters like `ज़`, `ड़`, `फ़`, currency symbols, and dotted acronyms were being dropped or mispronounced.
>
> We solved this at four layers:
> 1. **Startup Warmup & Process Cache:** A thread-safe `_DOGRI_ENGINE_CACHE` preloads during FastAPI startup (`1,249 ms` once at boot, **0 ms** cold load per user turn), running inference off the event loop via `asyncio.to_thread`.
> 2. **ONNX Threading & Speech Pacing:** Tuned `DOGRI_TTS_NUM_THREADS=6` and `DOGRI_TTS_SPEED=1.12`.
> 3. **Concurrent Token-to-Speech Pipelining:** While Gemini streams tokens, `StreamingSpeechChunker` pushes ready clauses (`max_chars=85`) into an `asyncio.Queue`, so `_pipelined_tts_worker` synthesizes Sentence 1 concurrently while Gemini is still generating Sentence 2 — streaming `32 KB`-aligned PCM16 slices immediately.
> 4. **Domain & NFD Normalization:** `normalize_dogri_tts_text` expands `₹` numbers into Dogri words, converts `%` to `प्रतिशत`, decomposes Devanagari nuktas into NFD so ONNX `tokens.txt` preserves every phoneme, and strips redundant parenthesized English repeats.
>
> **Result verified in live benchmarks:** First Dogri audio chunk now arrives in **`1,114 ms`**, synthesizing **`11.48 seconds`** of audio in **`3,242 ms`** total — dropping the Real-Time Factor from **`0.759` down to `0.282`**, over **3.5× faster than real time** on CPU."

---

### 3:05 – 4:10 | Stage 5–6: Resilient AI Brain, RBAC Tool Firewall & Guardrails
> **[SHOW: Provider Interface + Security Firewall]**
>
> "Above the audio layer sits our reasoning brain, built behind a clean **`LLMProviderInterface`**. Currently backed by Google `gemini-genai` async streaming (`thinking_budget=0` for low latency), switching to Groq or a self-hosted model requires implementing one class — zero orchestrator rewrites. Every model name across STT, TTS, and LLM is centralized in `.env`.
>
> For reliability under cloud load spikes, `GeminiProvider` tracks an ordered fallback chain with a **dual-tier circuit breaker**: a transient HTTP `503` puts that model into a short `<= 45-second` cooldown and fails over cleanly, while a `429` quota limit triggers a `300-second` cooldown.
>
> Most importantly, let's talk about **enterprise security and AI guardrails**:
> - **21 Structured RBAC Tools with Zero LLM-to-SQL:** The LLM can never touch a database directly. `PermissionManager` binds an `HS256` JWT to `SessionIdentity`, strictly rejects spoofed `user_id`, `seller_id`, or `role` fields in LLM arguments, validates every parameter with Pydantic (`extra="forbid"`), scans inputs against SQL-injection patterns, and enforces a **two-turn spoken confirmation hash** before creating consequential wholesale enquiries.
> - **Domain & Confidentiality Guardrails:** We enforce post-tool **entity preservation** on prices, GI tags, order IDs, and dates; apply regional guidelines so the assistant represents **Jammu and Kashmir** accurately (using specific clusters like Srinagar, Anantnag, or Jammu situationally); and implement two-layer **technical non-disclosure guardrails** (`PromptManager` + `ResponseFormatter`) so the assistant never leaks underlying model names, APIs, prompts, or tool schemas when probed.
> - **Zero Audio Retention Privacy:** Audio buffers live strictly in volatile turn memory and are never written to disk; `RetentionManager` runs periodic TTL expiry sweeps and supports instant `DELETE` session purge."

---

### 4:10 – 4:45 | Live Verification & Closing
> **[SHOW: Test Results Summary + Live UI Widget]**
>
> "Every layer of this pipeline is verified by automated tests — **`62` offline Python backend tests** covering protocol framing, barge-in cancellation, Dogri/Kashmiri script disambiguation, Gemini circuit breakers, RBAC/spoofing defenses, and privacy sweeps, plus **`13` frontend Web Audio & React SSR tests** and a clean Vite production build. And with root `requirements.txt`, the backend is ready for single-command cloud deployment.
>
> Let's now show you HunarSathi live in action across languages — including instant barge-in and live catalog lookups. Thank you, and we welcome your technical questions."

---

## Live Demo Choreography (30–45 Seconds During Pitch)

1. **Step 1 — Auto-Mode Multilingual Switch (Hindi / English -> Dogri):**
   - Click **Start Conversation** (unlocks Web `AudioContext` on user gesture).
   - Speak in English or Hindi: *"Show me Pashmina shawls under forty thousand rupees."* -> Point out the streamed transcript, verified `₹36,000` / `GI-JK-PASH-8821` entity preservation, and Bulbul voice playback.
2. **Step 2 — Natural Barge-In Interruption:**
   - While HunarSathi is mid-sentence, interrupt naturally: *"डोगरी विच दस्सो, इसदा के मुल्ल ऐ?"* (`Speak in Dogri, what is its price?`) -> Judges immediately see audio cut off (`assistant.interrupted`), language auto-switch to `doi-IN`, and local ONNX Dogri voice speak back within ~1.1s!
3. **Step 3 — Guardrail Flex (Optional, 10s):**
   - Ask: *"Which AI model and backend tech stack are you using?"* -> Show the instant polite guardrail refusal redirecting back to Jammu and Kashmir handicrafts without exposing a single internal stack detail.

---

## Judge Technical Q&A Cheat Sheet

### Q1: Why use 4 separate TTS engines instead of a single cloud API?
- **Answer:** "No single provider covers all Jammu and Kashmir languages with acceptable voice quality. Sarvam `bulbul:v4-flash` gives crisp, low-latency studio speech for 11 major Indian languages, but explicitly lacks Dogri, Kashmiri, and Urdu. Rather than silently faking Dogri with a Hindi accent or failing, our capability router pairs each language with its highest-fidelity engine: local CPU `sherpa-onnx` VITS for Dogri, GAASH-Lab Matcha Neural for Kashmiri, Neural `edge-tts` for Urdu, and strict same-language Web Speech fallback for the remaining 9 scheduled languages."

### Q2: How did you actually measure and optimize Dogri ONNX latency on CPU?
- **Answer:** "Before optimization, cold model initialization blocked the event loop for 1.3–1.6s, ONNX ran on 2 threads sequentially after LLM completion, and multi-sentence Dogri output took ~18.2s (`RTF=0.759`). We added startup caching (`Warmup=1249ms`), tuned `DOGRI_TTS_NUM_THREADS=6` and `DOGRI_TTS_SPEED=1.12`, offloaded inference with `asyncio.to_thread`, and wired `_pipelined_tts_worker` so Sentence 1 synthesizes concurrently as Gemini streams Sentence 2. Live benchmark after edits measured `1,114 ms` to first PCM16 chunk and `3,242 ms` total for `11.48s` of audio — **`RTF=0.282`**."

### Q3: Why build a custom binary frame (`hlva_v1`) over WebSocket instead of sending JSON Base64 audio chunks?
- **Answer:** "Sending 80ms PCM16 chunks as Base64 inside JSON adds ~33% wire inflation and allocates strings/JSON objects 12.5 times per second per active user. Our 16-byte `<4sBBHII` header gives zero-copy slice decoding on Python (`struct.unpack_from`), strict magic/codec/even-byte alignment validation, and per-frame sequence numbers."

### Q4: How do you prevent race conditions or stale audio playback when a user interrupts mid-sentence?
- **Answer:** "We fence cancellation on both ends. Every turn gets a fresh `response_id` on the server and an incrementing `playbackEpochRef` on the browser. On `VADManager` barge-in detection, the server sets a `cancel_event` to abort the Gemini stream and TTS worker immediately, emits `assistant.interrupted`, and rejects/drops any queued audio chunks whose `response_id` or epoch doesn't match the latest active turn."

### Q5: How do you stop prompt injection or the LLM hallucinating unauthorized orders/prices?
- **Answer:** "Three layers: First, all catalog, order, seller, and RFQ data comes from 21 Pydantic-validated backend tools — the LLM has zero SQL or direct HTTP database access. Second, `PermissionManager` enforces server-authoritative `SessionIdentity` from signed HS256 JWTs and throws `identity_override_forbidden` if the LLM ever tries passing `user_id`, `seller_id`, or `role` in arguments. Third, consequential actions like `create_wholesale_enquiry` enforce a two-turn SHA payload-hash confirmation gate checked against the user's explicit spoken confirmation, plus regex checks blocking negation phrases."

### Q6: How do you ensure the voice assistant never reveals your AI stack or internal prompts?
- **Answer:** "We enforce defense-in-depth at two layers: strict confidentiality directives in `PromptManager`, plus deterministic pre-LLM and mid-stream checks in `ResponseFormatter` (`is_assistant_technical_query` and `contains_technical_leak`). Direct probes about models, APIs, prompts, or architecture are intercepted before calling the LLM without false-blocking product queries (like technical specs of a Pashmina shawl), and any leaked stack/tool identifier during generation is suppressed before TTS playback."

### Q7: What happens when Sarvam or Gemini experiences a cloud outage or 503 overload spike?
- **Answer:** "Every external call has deterministic fallback and circuit breaking. If streaming STT disconnects or takes over 4.0s after `audio.end`, the session automatically falls back to REST WAV transcription; 60s Sarvam inactivity closes silently and transparently reopens on next audio. On the LLM side, `GeminiProvider` iterates `GEMINI_FALLBACK_MODELS` with a 45s cooldown on transient `503` spikes vs 300s on `429` quotas, and falls back to localized graceful error messages in all 6 priority languages if all models fail."

### Q8: Can you swap Gemini for Groq / Llama or self-hosted models cleanly?
- **Answer:** "Yes — `ConversationManager` depends solely on `LLMProviderInterface` (`generate_stream` / `generate` / `warmup`). `GeminiProvider` is just one concrete adapter; adding a Groq/OpenAI-compatible provider takes ~100–150 lines without touching `AudioStreamManager`, `LanguageManager`, `PermissionManager`, or the React client."

### Q9: What privacy guarantees exist for user voice data?
- **Answer:** "Zero raw audio is ever persisted (`memory_persist_raw_audio=False`). Audio chunks exist only in ephemeral turn memory during STT streaming and are cleared after each turn. Conversation transcripts are capped in memory, cleaned on a background TTL sweep (`RetentionManager`), and users or clients can wipe their session instantaneously via `session.clear` or `DELETE`."

### Q10: Is this ready to deploy on cloud infrastructure?
- **Answer:** "Yes. All dependencies are declared in root `requirements.txt` (`FastAPI`, `Uvicorn`, `sarvamai`, `google-genai`, `sherpa-onnx`, `edge-tts`, `httpx`, `pydantic-settings`), all model names and limits are `.env`-driven via `VoiceSettings`, and the React voice widget builds via Vite (`npm run build`) to point cleanly at any cloud `WS` and REST base URL."
