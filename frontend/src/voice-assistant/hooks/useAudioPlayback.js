/**
 * React hook for progressive streaming TTS playback with response_id fencing and instant barge-in stop.
 * - `linear16`: byte-aligned serialized Web Audio PCM scheduling with user-gesture AudioContext unlock.
 * - `mp3`/`wav`/`opus`/`aac`/`flac`: decoded reliably via Web Audio `decodeAudioData` with Blob `<audio>` fallback.
 * - `native_fallback`: delegates cleanly to Web Speech API (`speechSynthesis`) with strict same-language voice matching.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  alignPcm16Chunk,
  base64ToArrayBuffer,
  pcm16BytesToFloat32
} from "../services/audioProcessor.js";
import { speakWithNativeFallback, stopNativeSpeech } from "../services/nativeSpeechFallback.js";

const _CODEC_MIME_TYPES = {
  mp3: "audio/mpeg",
  wav: "audio/wav",
  opus: "audio/opus",
  aac: "audio/aac",
  flac: "audio/flac"
};

export function useAudioPlayback({ nativeFallbackConfig = {} } = {}) {
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [fallbackNotice, setFallbackNotice] = useState("");

  const audioCtxRef = useRef(null);
  const scheduledSourcesRef = useRef(new Set());
  const nextStartTimeRef = useRef(0);
  const pcmRemainderRef = useRef(null);
  const pcmQueuePromiseRef = useRef(Promise.resolve());
  const pcmChunksScheduledRef = useRef(0);

  const blobAudioRef = useRef(null);
  const blobUrlRef = useRef(null);

  const activeResponseIdRef = useRef(null);
  const activeCodecRef = useRef(null);
  const encodedChunksRef = useRef([]);
  const playbackEpochRef = useRef(0);

  const ensureAudioContext = useCallback(async () => {
    if (typeof window === "undefined") return null;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!audioCtxRef.current || audioCtxRef.current.state === "closed") {
      audioCtxRef.current = new Ctx();
    }
    if (audioCtxRef.current.state === "suspended") {
      try {
        await audioCtxRef.current.resume();
      } catch (_err) {
        return audioCtxRef.current;
      }
    }
    return audioCtxRef.current;
  }, []);

  /**
   * Synchronously warm/resume Web Audio inside user click gestures so later async WS audio never stalls
   * under browser autoplay restrictions.
   */
  const unlockAudio = useCallback(() => {
    if (typeof window === "undefined") return;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) {
      try {
        if (!audioCtxRef.current || audioCtxRef.current.state === "closed") {
          audioCtxRef.current = new Ctx();
        }
        if (audioCtxRef.current.state === "suspended") {
          audioCtxRef.current.resume().catch(() => {});
        }
      } catch (_err) {}
    }
  }, []);

  const teardownBlobAudio = useCallback(() => {
    if (blobAudioRef.current) {
      try {
        blobAudioRef.current.onended = null;
        blobAudioRef.current.onerror = null;
        blobAudioRef.current.pause();
        blobAudioRef.current.src = "";
      } catch (_e) {}
      blobAudioRef.current = null;
    }
    if (blobUrlRef.current && typeof URL !== "undefined") {
      try {
        URL.revokeObjectURL(blobUrlRef.current);
      } catch (_e) {}
      blobUrlRef.current = null;
    }
  }, []);

  const stopPlayback = useCallback(() => {
    playbackEpochRef.current += 1;
    activeResponseIdRef.current = null;
    activeCodecRef.current = null;
    encodedChunksRef.current = [];
    pcmRemainderRef.current = null;
    pcmChunksScheduledRef.current = 0;
    pcmQueuePromiseRef.current = Promise.resolve();
    nextStartTimeRef.current = 0;

    for (const source of scheduledSourcesRef.current) {
      try {
        source.onended = null;
        source.stop();
        source.disconnect();
      } catch (_e) {}
    }
    scheduledSourcesRef.current.clear();
    teardownBlobAudio();
    stopNativeSpeech();
    setIsSpeaking(false);
  }, [teardownBlobAudio]);

  const beginResponse = useCallback(
    (responseId) => {
      stopPlayback();
      activeResponseIdRef.current = responseId || null;
      setFallbackNotice("");
    },
    [stopPlayback]
  );

  const schedulePcm16Buffer = useCallback(
    async (rawBuf, sampleRate, epoch) => {
      if (epoch !== playbackEpochRef.current) return;
      const ctx = await ensureAudioContext();
      if (!ctx || epoch !== playbackEpochRef.current) return;

      const { alignedBytes, nextPendingByte } = alignPcm16Chunk(rawBuf, pcmRemainderRef.current);
      pcmRemainderRef.current = nextPendingByte;
      const floatSamples = pcm16BytesToFloat32(alignedBytes);
      if (floatSamples.length === 0) return;

      const rate = sampleRate || 22050;
      const audioBuffer = ctx.createBuffer(1, floatSamples.length, rate);
      audioBuffer.getChannelData(0).set(floatSamples);

      const source = ctx.createBufferSource();
      source.buffer = audioBuffer;
      source.connect(ctx.destination);
      const startAt = Math.max(ctx.currentTime + 0.025, nextStartTimeRef.current);
      nextStartTimeRef.current = startAt + audioBuffer.duration;
      scheduledSourcesRef.current.add(source);
      pcmChunksScheduledRef.current += 1;
      setIsSpeaking(true);

      source.onended = () => {
        scheduledSourcesRef.current.delete(source);
        if (scheduledSourcesRef.current.size === 0 && epoch === playbackEpochRef.current) {
          setIsSpeaking(false);
        }
      };
      source.start(startAt);
    },
    [ensureAudioContext]
  );

  const enqueueAudioChunk = useCallback(
    (chunkEvent) => {
      if (!chunkEvent?.response_id || !chunkEvent?.audio_b64) return;
      if (activeResponseIdRef.current === null) {
        activeResponseIdRef.current = chunkEvent.response_id;
      } else if (chunkEvent.response_id !== activeResponseIdRef.current) {
        return;
      }

      const codec = chunkEvent.codec || "linear16";
      activeCodecRef.current = codec;
      const epoch = playbackEpochRef.current;
      const buf = base64ToArrayBuffer(chunkEvent.audio_b64);
      if (!buf || buf.byteLength === 0) return;

      if (codec === "linear16") {
        // Chain scheduling sequentially so async context unlock never reorders PCM frames
        pcmQueuePromiseRef.current = pcmQueuePromiseRef.current
          .then(() => schedulePcm16Buffer(buf, chunkEvent.sample_rate || 22050, epoch))
          .catch(() => {});
        return;
      }

      encodedChunksRef.current.push(buf);
    },
    [schedulePcm16Buffer]
  );

  const playBlobAudioElement = useCallback(
    (mergedBytes, mimeType, epoch) =>
      new Promise((resolve) => {
        if (
          typeof Audio === "undefined" ||
          typeof Blob === "undefined" ||
          typeof URL === "undefined" ||
          typeof URL.createObjectURL !== "function"
        ) {
          resolve(false);
          return;
        }
        teardownBlobAudio();
        const blob = new Blob([mergedBytes], { type: mimeType || "audio/mpeg" });
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        blobUrlRef.current = url;
        blobAudioRef.current = audio;

        audio.onended = () => {
          teardownBlobAudio();
          if (epoch === playbackEpochRef.current) {
            setIsSpeaking(false);
          }
          resolve(true);
        };
        audio.onerror = () => {
          teardownBlobAudio();
          if (epoch === playbackEpochRef.current) {
            setIsSpeaking(false);
          }
          resolve(false);
        };
        setIsSpeaking(true);
        const playPromise = audio.play();
        if (playPromise && typeof playPromise.catch === "function") {
          playPromise.catch(() => {
            teardownBlobAudio();
            if (epoch === playbackEpochRef.current) {
              setIsSpeaking(false);
            }
            resolve(false);
          });
        }
      }),
    [teardownBlobAudio]
  );

  const finalizeAudioResponse = useCallback(
    async ({ responseId, codec = null, ttsMode = "sarvam", fullText = "", languageCode = "en-IN" }) => {
      if (responseId && activeResponseIdRef.current && responseId !== activeResponseIdRef.current) {
        return;
      }
      const epoch = playbackEpochRef.current;
      const effectiveCodec = codec || activeCodecRef.current || "linear16";

      if (ttsMode === "native_fallback") {
        setIsSpeaking(true);
        const outcome = await speakWithNativeFallback(fullText, languageCode, nativeFallbackConfig);
        if (epoch !== playbackEpochRef.current) return;
        if (!outcome.ok && outcome.message) {
          setFallbackNotice(outcome.message);
        }
        setIsSpeaking(false);
        return;
      }

      if (ttsMode === "text_only") {
        setIsSpeaking(false);
        return;
      }

      if (effectiveCodec === "linear16") {
        await pcmQueuePromiseRef.current;
        if (epoch !== playbackEpochRef.current) return;
        if (pcmChunksScheduledRef.current === 0 && fullText) {
          setIsSpeaking(true);
          const outcome = await speakWithNativeFallback(fullText, languageCode, nativeFallbackConfig);
          if (epoch === playbackEpochRef.current) {
            if (!outcome.ok && outcome.message) {
              setFallbackNotice(outcome.message);
            }
            setIsSpeaking(false);
          }
        } else if (scheduledSourcesRef.current.size === 0) {
          setIsSpeaking(false);
        }
        return;
      }

      const chunks = encodedChunksRef.current;
      encodedChunksRef.current = [];
      if (!chunks.length) {
        if (fullText) {
          setIsSpeaking(true);
          const outcome = await speakWithNativeFallback(fullText, languageCode, nativeFallbackConfig);
          if (epoch === playbackEpochRef.current) {
            if (!outcome.ok && outcome.message) {
              setFallbackNotice(outcome.message);
            }
            setIsSpeaking(false);
          }
        } else {
          setIsSpeaking(false);
        }
        return;
      }

      const totalLen = chunks.reduce((sum, b) => sum + b.byteLength, 0);
      const merged = new Uint8Array(totalLen);
      let offset = 0;
      for (const b of chunks) {
        merged.set(new Uint8Array(b), offset);
        offset += b.byteLength;
      }

      try {
        const ctx = await ensureAudioContext();
        if (ctx && epoch === playbackEpochRef.current) {
          const audioBuffer = await ctx.decodeAudioData(merged.buffer.slice(0));
          if (epoch !== playbackEpochRef.current) return;

          const source = ctx.createBufferSource();
          source.buffer = audioBuffer;
          source.connect(ctx.destination);
          scheduledSourcesRef.current.add(source);
          setIsSpeaking(true);

          source.onended = () => {
            scheduledSourcesRef.current.delete(source);
            if (scheduledSourcesRef.current.size === 0 && epoch === playbackEpochRef.current) {
              setIsSpeaking(false);
            }
          };
          source.start(0);
          return;
        }
      } catch (_decodeErr) {}

      if (epoch !== playbackEpochRef.current) return;
      const mimeType = _CODEC_MIME_TYPES[effectiveCodec] || "audio/mpeg";
      const playedViaElement = await playBlobAudioElement(merged, mimeType, epoch);
      if (playedViaElement || epoch !== playbackEpochRef.current) return;

      const outcome = await speakWithNativeFallback(fullText, languageCode, nativeFallbackConfig);
      if (epoch === playbackEpochRef.current) {
        if (!outcome.ok && outcome.message) {
          setFallbackNotice(outcome.message);
        }
        setIsSpeaking(false);
      }
    },
    [ensureAudioContext, nativeFallbackConfig, playBlobAudioElement]
  );

  useEffect(() => {
    return () => {
      stopPlayback();
      if (audioCtxRef.current) {
        audioCtxRef.current.close().catch(() => {});
        audioCtxRef.current = null;
      }
    };
  }, [stopPlayback]);

  return {
    isSpeaking,
    fallbackNotice,
    unlockAudio,
    beginResponse,
    enqueueAudioChunk,
    finalizeAudioResponse,
    stopPlayback
  };
}
