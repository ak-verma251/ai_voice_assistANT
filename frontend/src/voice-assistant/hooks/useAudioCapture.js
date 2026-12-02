/**
 * React hook for explicit-gesture AudioWorklet microphone capture (16 kHz mono PCM).
 * Never requests microphone access until `startCapture()` is invoked by the user.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { DEFAULT_VOICE_CONFIG } from "../config/voiceConfig.js";
import { AUDIO_WORKLET_PROCESSOR_SOURCE } from "../services/audioProcessor.js";

export function useAudioCapture({
  targetSampleRate = DEFAULT_VOICE_CONFIG.targetSampleRate,
  chunkDurationMs = DEFAULT_VOICE_CONFIG.chunkDurationMs,
  onAudioChunk,
  onPermissionDenied,
  onError
} = {}) {
  const [isCapturing, setIsCapturing] = useState(false);
  const [isMuted, setIsMuted] = useState(false);
  const [permissionState, setPermissionState] = useState("prompt");
  const [inputLevel, setInputLevel] = useState(0);

  const isMutedRef = useRef(false);
  const streamRef = useRef(null);
  const audioCtxRef = useRef(null);
  const workletNodeRef = useRef(null);
  const sourceNodeRef = useRef(null);
  const workletUrlRef = useRef(null);

  const stopCapture = useCallback(async () => {
    if (workletNodeRef.current) {
      try {
        workletNodeRef.current.port.onmessage = null;
        workletNodeRef.current.disconnect();
      } catch (_e) {}
      workletNodeRef.current = null;
    }
    if (sourceNodeRef.current) {
      try {
        sourceNodeRef.current.disconnect();
      } catch (_e) {}
      sourceNodeRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (audioCtxRef.current) {
      try {
        await audioCtxRef.current.close();
      } catch (_e) {}
      audioCtxRef.current = null;
    }
    if (workletUrlRef.current) {
      URL.revokeObjectURL(workletUrlRef.current);
      workletUrlRef.current = null;
    }
    setIsCapturing(false);
    setInputLevel(0);
  }, []);

  const startCapture = useCallback(async () => {
    if (isCapturing) return true;
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      const err = new Error("Microphone capture is not supported in this browser.");
      onError?.(err);
      return false;
    }

    try {
      const mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true
        }
      });
      setPermissionState("granted");
      streamRef.current = mediaStream;

      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      audioCtxRef.current = ctx;
      if (ctx.state === "suspended") {
        await ctx.resume();
      }

      const source = ctx.createMediaStreamSource(mediaStream);
      sourceNodeRef.current = source;

      if (ctx.audioWorklet && typeof Blob !== "undefined") {
        const blob = new Blob([AUDIO_WORKLET_PROCESSOR_SOURCE], { type: "application/javascript" });
        const workletUrl = URL.createObjectURL(blob);
        workletUrlRef.current = workletUrl;
        await ctx.audioWorklet.addModule(workletUrl);

        const node = new AudioWorkletNode(ctx, "hunarlink-capture-processor", {
          processorOptions: { targetSampleRate, chunkDurationMs }
        });
        node.port.onmessage = (evt) => {
          if (isMutedRef.current) return;
          const { pcmBuffer, rms } = evt.data || {};
          setInputLevel(rms || 0);
          if (pcmBuffer && onAudioChunk) {
            onAudioChunk(new Uint8Array(pcmBuffer), rms || 0);
          }
        };
        source.connect(node);
        // Connect silently via zero-gain sink only if needed by browser scheduler
        const silentGain = ctx.createGain();
        silentGain.gain.value = 0;
        node.connect(silentGain);
        silentGain.connect(ctx.destination);
        workletNodeRef.current = node;
      } else {
        throw new Error("AudioWorklet is unavailable in this browser.");
      }

      setIsCapturing(true);
      return true;
    } catch (err) {
      await stopCapture();
      if (err?.name === "NotAllowedError" || err?.name === "PermissionDeniedError") {
        setPermissionState("denied");
        onPermissionDenied?.(err);
      } else {
        onError?.(err);
      }
      return false;
    }
  }, [chunkDurationMs, isCapturing, onAudioChunk, onError, onPermissionDenied, stopCapture, targetSampleRate]);

  const setMuted = useCallback((muted) => {
    isMutedRef.current = Boolean(muted);
    setIsMuted(Boolean(muted));
    if (streamRef.current) {
      streamRef.current.getAudioTracks().forEach((t) => {
        t.enabled = !isMutedRef.current;
      });
    }
  }, []);

  useEffect(() => {
    return () => {
      stopCapture();
    };
  }, [stopCapture]);

  return {
    isCapturing,
    isMuted,
    permissionState,
    inputLevel,
    startCapture,
    stopCapture,
    setMuted
  };
}
