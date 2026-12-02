import React from "react";
import LanguageSelector from "./LanguageSelector.jsx";
import TranscriptDisplay from "./TranscriptDisplay.jsx";
import VoiceWaveform from "./VoiceWaveform.jsx";

export default function ConversationPanel({
  position = "bottom-left",
  assistantPhase,
  connectionStatus,
  sessionInfo,
  processingStage,
  activeToolName,
  isCapturing,
  isMuted,
  permissionState,
  inputLevel,
  isSpeaking,
  fallbackNotice,
  preferredLanguage,
  selectedSpeaker,
  history,
  interimTranscript,
  streamingReply,
  errorMessage,
  userRole,
  onClose,
  onStartConversation,
  onStopConversation,
  onFinishTurn,
  onToggleMute,
  onInterrupt,
  onReconnect,
  onChangeLanguage,
  onChangeSpeaker,
  onDismissError,
  onClearHistory
}) {
  const posClass = position === "bottom-right" ? "hlv-pos-right" : "hlv-pos-left";
  const showReconnect =
    connectionStatus === "failed" ||
    (connectionStatus === "disconnected" && Boolean(errorMessage));
  const showInterrupt = isSpeaking || assistantPhase === "thinking";

  return (
    <section
      className={`hlv-panel ${posClass}`}
      role="dialog"
      aria-label="HunarLink Real-Time Voice Assistant"
    >
      <header className="hlv-header">
        <div className="hlv-brand">
          <span className="hlv-avatar" aria-hidden="true">H</span>
          <h2 className="hlv-title">HunarSathi Voice</h2>
        </div>

        <div className="hlv-header-actions">
          {history.length > 0 && (
            <button
              type="button"
              className="hlv-icon-btn"
              onClick={onClearHistory}
              title="Clear conversation history"
              aria-label="Clear conversation history"
            >
              Clear
            </button>
          )}
          <button
            type="button"
            className="hlv-icon-btn hlv-close-btn"
            onClick={onClose}
            aria-label="Minimize voice assistant"
          >
            ✕
          </button>
        </div>
      </header>

      <LanguageSelector
        preferredLanguage={preferredLanguage}
        selectedSpeaker={selectedSpeaker}
        sessionInfo={sessionInfo}
        onChangeLanguage={onChangeLanguage}
        onChangeSpeaker={onChangeSpeaker}
        disabled={connectionStatus === "connecting"}
      />

      <VoiceWaveform
        phase={assistantPhase}
        processingStage={processingStage}
        activeToolName={activeToolName}
        inputLevel={inputLevel}
        isMuted={isMuted}
      />

      {(errorMessage || permissionState === "denied") && (
        <div className="hlv-error-banner" role="alert">
          <div className="hlv-error-text">
            {errorMessage ||
              "Microphone access is blocked. Allow microphone permission in your browser and click Start Conversation."}
          </div>
          <div className="hlv-error-actions">
            {showReconnect && (
              <button type="button" className="hlv-mini-btn hlv-mini-primary" onClick={onReconnect}>
                Reconnect
              </button>
            )}
            <button type="button" className="hlv-mini-btn" onClick={onDismissError}>
              Dismiss
            </button>
          </div>
        </div>
      )}

      <TranscriptDisplay
        history={history}
        interimTranscript={interimTranscript}
        streamingReply={streamingReply}
        fallbackNotice={fallbackNotice}
      />

      <footer className="hlv-controls">
        {!isCapturing ? (
          <button
            type="button"
            className="hlv-btn hlv-btn-primary"
            onClick={onStartConversation}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
              <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
              <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
            </svg>
            <span>{history.length > 0 ? "Resume Mic" : "Start Conversation"}</span>
          </button>
        ) : (
          <>
            <button
              type="button"
              className="hlv-btn hlv-btn-danger"
              onClick={onStopConversation}
            >
              Stop
            </button>

            <button
              type="button"
              className={`hlv-btn ${isMuted ? "hlv-btn-warn" : "hlv-btn-secondary"}`}
              onClick={onToggleMute}
              aria-pressed={isMuted}
            >
              {isMuted ? "Unmute" : "Mute"}
            </button>

            <button
              type="button"
              className="hlv-btn hlv-btn-secondary"
              onClick={onFinishTurn}
              title="Send current speech turn now"
            >
              Send Turn
            </button>
          </>
        )}

        {showInterrupt && (
          <button
            type="button"
            className="hlv-btn hlv-btn-interrupt"
            onClick={() => onInterrupt("user_cancel")}
          >
            Interrupt
          </button>
        )}

        {showReconnect && !isCapturing && (
          <button
            type="button"
            className="hlv-btn hlv-btn-secondary"
            onClick={onReconnect}
          >
            Reconnect
          </button>
        )}
      </footer>
    </section>
  );
}
