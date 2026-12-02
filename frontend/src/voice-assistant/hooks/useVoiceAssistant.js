/**
 * Unified React state-machine hook coordinating WebSocket connection,
 * explicit-gesture microphone capture, progressive playback / Web Speech fallback,
 * language/speaker switching, barge-in cancellation, and transcript history.
 */

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { getSpeakersForLanguage } from "../config/languages.js";
import { DEFAULT_VOICE_CONFIG } from "../config/voiceConfig.js";
import { INITIAL_SESSION_STATE, deriveAssistantPhase, voiceSessionReducer } from "../services/sessionState.js";
import { useAudioCapture } from "./useAudioCapture.js";
import { useAudioPlayback } from "./useAudioPlayback.js";
import { useVoiceConnection } from "./useVoiceConnection.js";

export function useVoiceAssistant({
  wsUrl = DEFAULT_VOICE_CONFIG.wsUrl,
  authToken = null,
  pageContext = null,
  initialLanguage = "auto",
  initialSpeaker = null,
  nativeFallbackConfig = {}
} = {}) {
  const [isOpen, setIsOpen] = useState(false);
  const [preferredLanguage, setPreferredLanguage] = useState(initialLanguage);
  const [selectedSpeaker, setSelectedSpeaker] = useState(initialSpeaker);
  const [state, dispatch] = useReducer(voiceSessionReducer, INITIAL_SESSION_STATE);

  const historyRef = useRef(state.history);
  historyRef.current = state.history;

  const consecutiveSpeechFramesRef = useRef(0);
  const isSpeakingRef = useRef(false);
  const clientRefAlias = useRef(null);
  const latestTurnsRef = useRef(new Map());

  const playback = useAudioPlayback({ nativeFallbackConfig });
  isSpeakingRef.current = playback.isSpeaking;

  const handleServerEvent = useCallback(
    (evt) => {
      if (evt.type === "assistant.thinking" && evt.response_id) {
        if (evt.stage === "reasoning") {
          playback.beginResponse(evt.response_id);
        }
      } else if (evt.type === "assistant.text" && evt.response_id) {
        const prev = latestTurnsRef.current.get(evt.response_id) || {
          fullText: "",
          languageCode: evt.language_code || preferredLanguage,
          ttsMode: evt.tts_mode || "sarvam"
        };
        latestTurnsRef.current.set(evt.response_id, {
          fullText: evt.is_final
            ? evt.full_text || prev.fullText
            : prev.fullText + (evt.delta || ""),
          languageCode: evt.language_code || prev.languageCode,
          ttsMode: evt.tts_mode || prev.ttsMode
        });
      } else if (evt.type === "assistant.audio.chunk") {
        playback.enqueueAudioChunk(evt);
      } else if (evt.type === "assistant.audio.complete") {
        const syncedTurn = evt.response_id ? latestTurnsRef.current.get(evt.response_id) : null;
        const matchedTurn =
          syncedTurn ||
          [...historyRef.current]
            .reverse()
            .find((item) => item.role === "assistant" && item.responseId === evt.response_id);

        playback.finalizeAudioResponse({
          responseId: evt.response_id,
          ttsMode: evt.tts_mode || matchedTurn?.ttsMode || "sarvam",
          fullText: matchedTurn?.fullText || matchedTurn?.text || "",
          languageCode: matchedTurn?.languageCode || preferredLanguage
        });
      } else if (
        evt.type === "assistant.interrupted" ||
        (evt.type === "assistant.error" && evt.response_id && evt.recoverable === false)
      ) {
        playback.stopPlayback();
      }

      dispatch({ type: "SERVER_EVENT", event: evt });
    },
    [playback, preferredLanguage]
  );

  const handleSocketError = useCallback(() => {
    dispatch({
      type: "SET_ERROR",
      message: "Voice connection hiccup detected. Reconnecting automatically or click Reconnect.",
      recoverable: true
    });
  }, []);

  const connection = useVoiceConnection({
    wsUrl,
    onEvent: handleServerEvent,
    onError: handleSocketError
  });
  clientRefAlias.current = connection.clientRef;

  const interruptAssistant = useCallback(
    (reason = "user_cancel") => {
      playback.stopPlayback();
      connection.clientRef.current?.cancelResponse(reason);
    },
    [connection.clientRef, playback]
  );

  const handleCapturedAudioChunk = useCallback(
    (pcmBytes, rms) => {
      // Client-side optimistic barge-in onset detection during assistant speech
      const requiredFrames = DEFAULT_VOICE_CONFIG.bargeInConsecutiveFrames || 3;
      if (isSpeakingRef.current && rms >= DEFAULT_VOICE_CONFIG.bargeInRmsThreshold) {
        consecutiveSpeechFramesRef.current += 1;
        if (consecutiveSpeechFramesRef.current >= requiredFrames) {
          consecutiveSpeechFramesRef.current = 0;
          playback.stopPlayback();
          connection.clientRef.current?.cancelResponse("barge_in");
        }
      } else {
        consecutiveSpeechFramesRef.current = 0;
      }

      connection.clientRef.current?.sendAudioChunk(pcmBytes, DEFAULT_VOICE_CONFIG.targetSampleRate);
    },
    [connection.clientRef, playback]
  );

  const handleMicDenied = useCallback(() => {
    dispatch({
      type: "SET_ERROR",
      message:
        "Microphone permission was denied. Please allow microphone access in your browser site settings and click Start Mic to try again.",
      recoverable: true
    });
  }, []);

  const handleCaptureError = useCallback((err) => {
    dispatch({
      type: "SET_ERROR",
      message: err?.message || "Could not start browser microphone capture.",
      recoverable: true
    });
  }, []);

  const capture = useAudioCapture({
    targetSampleRate: DEFAULT_VOICE_CONFIG.targetSampleRate,
    chunkDurationMs: DEFAULT_VOICE_CONFIG.chunkDurationMs,
    onAudioChunk: handleCapturedAudioChunk,
    onPermissionDenied: handleMicDenied,
    onError: handleCaptureError
  });

  // Never auto-request mic permissions; only invoke inside explicit user click handler!
  const startConversation = useCallback(async () => {
    playback.unlockAudio();
    setIsOpen(true);
    dispatch({ type: "CLEAR_ERROR" });

    const micStarted = await capture.startCapture();
    if (!micStarted) {
      return false;
    }

    if (connection.status !== "ready" && connection.status !== "connecting") {
      connection.connect({
        preferredLanguage,
        speaker: selectedSpeaker,
        sampleRate: DEFAULT_VOICE_CONFIG.targetSampleRate,
        binaryFraming: DEFAULT_VOICE_CONFIG.binaryFraming,
        ttsCodec: DEFAULT_VOICE_CONFIG.ttsCodec,
        ttsSampleRate: DEFAULT_VOICE_CONFIG.ttsSampleRate,
        nativeFallbackEnabled: nativeFallbackConfig?.enabled !== false,
        authToken,
        pageContext
      });
    }
    return true;
  }, [
    authToken,
    capture,
    connection,
    nativeFallbackConfig?.enabled,
    pageContext,
    playback,
    preferredLanguage,
    selectedSpeaker
  ]);

  const stopConversation = useCallback(async () => {
    await capture.stopCapture();
    playback.stopPlayback();
    connection.disconnect("user_stopped");
    dispatch({ type: "RESET_TRANSIENT" });
  }, [capture, connection, playback]);

  const finishSpeakingTurn = useCallback(() => {
    playback.unlockAudio();
    connection.clientRef.current?.sendAudioEnd();
  }, [connection.clientRef, playback]);

  const toggleMute = useCallback(() => {
    capture.setMuted(!capture.isMuted);
  }, [capture]);

  const reconnect = useCallback(() => {
    playback.unlockAudio();
    dispatch({ type: "CLEAR_ERROR" });
    connection.reconnect({
      preferredLanguage,
      speaker: selectedSpeaker,
      sampleRate: DEFAULT_VOICE_CONFIG.targetSampleRate,
      binaryFraming: DEFAULT_VOICE_CONFIG.binaryFraming,
      ttsCodec: DEFAULT_VOICE_CONFIG.ttsCodec,
      ttsSampleRate: DEFAULT_VOICE_CONFIG.ttsSampleRate,
      nativeFallbackEnabled: nativeFallbackConfig?.enabled !== false,
      authToken,
      pageContext
    });
  }, [authToken, connection, nativeFallbackConfig?.enabled, pageContext, preferredLanguage, selectedSpeaker]);

  const changeLanguage = useCallback(
    (nextLang, nextSpeaker = null) => {
      const speakers = getSpeakersForLanguage(nextLang);
      const resolvedSpeaker =
        nextSpeaker || (speakers.length > 0 ? speakers[0].id : null);
      setPreferredLanguage(nextLang);
      setSelectedSpeaker(resolvedSpeaker);
      if (connection.clientRef.current) {
        connection.clientRef.current.changeLanguage(nextLang, resolvedSpeaker);
      }
    },
    [connection.clientRef]
  );

  const changeSpeaker = useCallback(
    (nextSpeaker) => {
      setSelectedSpeaker(nextSpeaker || null);
      if (connection.clientRef.current) {
        connection.clientRef.current.changeLanguage(preferredLanguage, nextSpeaker || null);
      }
    },
    [connection.clientRef, preferredLanguage]
  );

  // Stop active audio capture gracefully if connection fails permanently
  useEffect(() => {
    if (connection.status === "failed" && capture.isCapturing) {
      capture.stopCapture();
    }
  }, [capture, connection.status]);

  const assistantPhase = useMemo(
    () =>
      deriveAssistantPhase({
        connectionStatus: connection.status,
        isCapturing: capture.isCapturing && !capture.isMuted,
        isSpeaking: playback.isSpeaking,
        processingStage: state.processingStage,
        streamingReply: state.streamingReply,
        errorMessage: state.errorMessage
      }),
    [
      capture.isCapturing,
      capture.isMuted,
      connection.status,
      playback.isSpeaking,
      state.errorMessage,
      state.processingStage,
      state.streamingReply
    ]
  );

  const availableSpeakers = useMemo(
    () => getSpeakersForLanguage(preferredLanguage),
    [preferredLanguage]
  );

  const clearHistory = useCallback(() => {
    playback.stopPlayback();
    latestTurnsRef.current.clear();
    connection.clientRef.current?.clearSession("user_clear");
    dispatch({ type: "CLEAR_HISTORY" });
  }, [connection.clientRef, playback]);

  return {
    isOpen,
    setIsOpen,
    openPanel: () => setIsOpen(true),
    closePanel: () => setIsOpen(false),
    togglePanel: () => setIsOpen((prev) => !prev),

    assistantPhase,
    connectionStatus: connection.status,
    sessionInfo: connection.sessionInfo,
    processingStage: state.processingStage,
    activeToolName: state.activeToolName,

    isCapturing: capture.isCapturing,
    isMuted: capture.isMuted,
    permissionState: capture.permissionState,
    inputLevel: capture.inputLevel,

    isSpeaking: playback.isSpeaking,
    fallbackNotice: playback.fallbackNotice,

    preferredLanguage,
    selectedSpeaker,
    availableSpeakers,

    interimTranscript: state.interimTranscript,
    streamingReply: state.streamingReply,
    history: state.history,

    errorMessage: state.errorMessage,
    errorRecoverable: state.errorRecoverable,

    startConversation,
    stopConversation,
    finishSpeakingTurn,
    toggleMute,
    interruptAssistant,
    reconnect,
    changeLanguage,
    changeSpeaker,
    dismissError: () => dispatch({ type: "CLEAR_ERROR" }),
    clearHistory
  };
}
