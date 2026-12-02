/**
 * Pure session state reducer for the HunarLink Voice Assistant UI.
 * Keeps transcript history, streaming tokens, indicators, errors, and interruption state clean and testable.
 */

export const MAX_HISTORY_ITEMS = 40;

export const INITIAL_SESSION_STATE = {
  assistantPhase: "idle", // "idle" | "connecting" | "listening" | "thinking" | "speaking" | "error"
  processingStage: null, // null | "reasoning" | "tool_call" | "synthesizing"
  activeToolName: null,
  interimTranscript: "",
  streamingReply: null, // { responseId, text, languageCode, ttsMode, nativeVoiceCandidates, requiresConfirmation }
  history: [], // [{ id, role: "user"|"assistant"|"system", text, languageCode, ttsMode, interrupted, requiresConfirmation, timestamp }]
  errorMessage: null,
  errorRecoverable: true,
  lastSessionReady: null
};

function appendBoundedHistory(history, entry) {
  const next = [...history, entry];
  return next.length > MAX_HISTORY_ITEMS ? next.slice(next.length - MAX_HISTORY_ITEMS) : next;
}

export function deriveAssistantPhase({
  connectionStatus,
  isCapturing,
  isSpeaking,
  processingStage,
  streamingReply,
  errorMessage
}) {
  if (connectionStatus === "connecting" || connectionStatus === "reconnecting") {
    return "connecting";
  }
  if (isSpeaking) {
    return "speaking";
  }
  if (processingStage || streamingReply) {
    return "thinking";
  }
  if (isCapturing) {
    return "listening";
  }
  if (errorMessage && (connectionStatus === "failed" || connectionStatus === "disconnected")) {
    return "error";
  }
  return "idle";
}

export function voiceSessionReducer(state, action) {
  switch (action.type) {
    case "RESET_TRANSIENT":
      return {
        ...state,
        processingStage: null,
        activeToolName: null,
        interimTranscript: "",
        streamingReply: null,
        errorMessage: null
      };

    case "CLEAR_ERROR":
      return {
        ...state,
        errorMessage: null,
        errorRecoverable: true
      };

    case "CLEAR_HISTORY":
      return {
        ...state,
        history: [],
        interimTranscript: "",
        streamingReply: null
      };

    case "SET_ERROR":
      return {
        ...state,
        processingStage: null,
        activeToolName: null,
        errorMessage: action.message,
        errorRecoverable: action.recoverable !== false
      };

    case "ADD_SYSTEM_NOTICE":
      return {
        ...state,
        history: appendBoundedHistory(state.history, {
          id: `sys_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
          role: "system",
          text: action.text,
          languageCode: action.languageCode || null,
          timestamp: Date.now()
        })
      };

    case "SERVER_EVENT": {
      const evt = action.event || {};
      switch (evt.type) {
        case "session.ready":
          return {
            ...state,
            lastSessionReady: evt,
            errorMessage: null
          };

        case "transcript.partial":
          return {
            ...state,
            interimTranscript: evt.text || ""
          };

        case "transcript.final": {
          const text = String(evt.text || "").trim();
          return {
            ...state,
            interimTranscript: "",
            history: text
              ? appendBoundedHistory(state.history, {
                  id: `u_${evt.turn_id || Date.now()}`,
                  role: "user",
                  text,
                  languageCode: evt.detected_language || null,
                  confidence: evt.confidence ?? null,
                  timestamp: Date.now()
                })
              : state.history
          };
        }

        case "assistant.thinking":
          return {
            ...state,
            processingStage: evt.stage || "reasoning",
            activeToolName: evt.tool_name || null,
            errorMessage: null
          };

        case "assistant.text": {
          if (!evt.is_final) {
            const prevText =
              state.streamingReply && state.streamingReply.responseId === evt.response_id
                ? state.streamingReply.text
                : "";
            return {
              ...state,
              streamingReply: {
                responseId: evt.response_id,
                text: prevText + (evt.delta || ""),
                languageCode: evt.language_code || "en-IN",
                ttsMode: evt.tts_mode || "sarvam",
                nativeVoiceCandidates: evt.native_voice_candidates || [],
                requiresConfirmation: Boolean(evt.requires_confirmation)
              }
            };
          }

          const finalText = String(evt.full_text || state.streamingReply?.text || "").trim();
          return {
            ...state,
            processingStage:
              evt.tts_mode === "sarvam" || evt.tts_mode === "gateway_fallback"
                ? "synthesizing"
                : null,
            activeToolName: null,
            streamingReply: null,
            history: finalText
              ? appendBoundedHistory(state.history, {
                  id: `a_${evt.response_id || Date.now()}`,
                  responseId: evt.response_id,
                  role: "assistant",
                  text: finalText,
                  languageCode: evt.language_code || "en-IN",
                  ttsMode: evt.tts_mode || "sarvam",
                  nativeVoiceCandidates: evt.native_voice_candidates || [],
                  requiresConfirmation: Boolean(evt.requires_confirmation),
                  interrupted: false,
                  timestamp: Date.now()
                })
              : state.history
          };
        }

        case "assistant.audio.complete":
          return {
            ...state,
            processingStage: null,
            activeToolName: null
          };

        case "assistant.interrupted": {
          const cancelledId = evt.response_id;
          const partialDraft = state.streamingReply;
          let nextHistory = state.history;
          if (partialDraft && (!cancelledId || partialDraft.responseId === cancelledId) && partialDraft.text.trim()) {
            nextHistory = appendBoundedHistory(nextHistory, {
              id: `a_${partialDraft.responseId}_int`,
              responseId: partialDraft.responseId,
              role: "assistant",
              text: `${partialDraft.text.trim()} (interrupted)`,
              languageCode: partialDraft.languageCode,
              ttsMode: partialDraft.ttsMode,
              interrupted: true,
              timestamp: Date.now()
            });
          } else if (cancelledId) {
            nextHistory = nextHistory.map((item) =>
              item.responseId === cancelledId ? { ...item, interrupted: true } : item
            );
          }
          return {
            ...state,
            processingStage: null,
            activeToolName: null,
            streamingReply: null,
            history: nextHistory
          };
        }

        case "assistant.error":
          return {
            ...state,
            processingStage: null,
            activeToolName: null,
            streamingReply: null,
            errorMessage: evt.message || "Voice assistant encountered an error.",
            errorRecoverable: evt.recoverable !== false
          };

        default:
          return state;
      }
    }

    default:
      return state;
  }
}
