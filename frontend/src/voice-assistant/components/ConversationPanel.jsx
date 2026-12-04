import React from "react";
import JarvisCore from "./JarvisCore.jsx";
import LanguageSelector from "./LanguageSelector.jsx";
import TranscriptDisplay from "./TranscriptDisplay.jsx";
import VoiceWaveform from "./VoiceWaveform.jsx";

export default function ConversationPanel({
  variant = "floating",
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
  headerSlot = null,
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
  const isJarvis = variant === "jarvis";
  const posClass = position === "bottom-right" ? "hlv-pos-right" : "hlv-pos-left";
  const showReconnect =
    connectionStatus === "failed" ||
    (connectionStatus === "disconnected" && Boolean(errorMessage));
  const showInterrupt = isSpeaking || assistantPhase === "thinking";
  const activeChannel =
    sessionInfo?.active_response_language ||
    (preferredLanguage === "auto" ? "AUTO-DETECT" : preferredLanguage.toUpperCase());
  const linkLabel =
    connectionStatus === "ready" || connectionStatus === "connected"
      ? "LINK ONLINE"
      : connectionStatus === "connecting"
      ? "SYNCING"
      : connectionStatus === "failed"
      ? "FAULT"
      : "STANDBY";

  const controlButtons = (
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
  );

  const errorBanner = (errorMessage || permissionState === "denied") && (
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
  );

  return (
    <section
      className={`hlv-panel hlv-variant-${variant} ${isJarvis ? "hlv-jarvis-shell" : posClass}`}
      role={isJarvis ? "main" : "dialog"}
      aria-label="HunarLink Real-Time Voice Assistant"
    >
      <header className="hlv-header">
        <div className="hlv-brand">
          <span className="hlv-avatar" aria-hidden="true">H</span>
          <div className="hlv-brand-copy">
            <h2 className="hlv-title">HunarSathi Voice</h2>
            <div className="hlv-subtitle">ACOUSTIC MATRIX // JAMMU &amp; KASHMIR</div>
          </div>
        </div>

        <div className="hlv-header-actions">
          <span className={`hlv-hud-pill hlv-link-${connectionStatus || "disconnected"}`}>
            {linkLabel}
          </span>
          <span className="hlv-hud-pill hlv-hud-chan">CH // {activeChannel}</span>
          {headerSlot}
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
          {!isJarvis && (
            <button
              type="button"
              className="hlv-icon-btn hlv-close-btn"
              onClick={onClose}
              aria-label="Minimize voice assistant"
            >
              ✕
            </button>
          )}
        </div>
      </header>

      {isJarvis ? (
        <div className="hlv-jarvis-workspace">
          <div className="hlv-jarvis-deck">
            <div className="hlv-module-head">
              <span>ACOUSTIC REACTOR CORE</span>
              <span>SYS // {assistantPhase.toUpperCase()}</span>
            </div>

            <JarvisCore
              phase={assistantPhase}
              processingStage={processingStage}
              inputLevel={inputLevel}
              isCapturing={isCapturing}
              isMuted={isMuted}
              isSpeaking={isSpeaking}
              onStartConversation={onStartConversation}
              onInterrupt={onInterrupt}
              onReconnect={onReconnect}
              onFinishTurn={onFinishTurn}
            />

            <VoiceWaveform
              phase={assistantPhase}
              processingStage={processingStage}
              activeToolName={activeToolName}
              inputLevel={inputLevel}
              isMuted={isMuted}
            />

            <LanguageSelector
              preferredLanguage={preferredLanguage}
              selectedSpeaker={selectedSpeaker}
              sessionInfo={sessionInfo}
              onChangeLanguage={onChangeLanguage}
              onChangeSpeaker={onChangeSpeaker}
              disabled={connectionStatus === "connecting"}
            />

            {controlButtons}
          </div>

          <div className="hlv-jarvis-console">
            <div className="hlv-module-head">
              <span>COMMUNICATION LOG // TELEMETRY</span>
              <span>
                {history.length} {history.length === 1 ? "TURN" : "TURNS"} · 23 CHANNELS
              </span>
            </div>

            {errorBanner}

            <TranscriptDisplay
              history={history}
              interimTranscript={interimTranscript}
              streamingReply={streamingReply}
              fallbackNotice={fallbackNotice}
            />

            <div className="hlv-telemetry-footer">
              <div className="hlv-tele-stat">
                <span className="hlv-tele-k">STREAM</span>
                <span className="hlv-tele-v">{isCapturing ? "FULL-DUPLEX LIVE" : "ON STANDBY"}</span>
              </div>
              <div className="hlv-tele-stat">
                <span className="hlv-tele-k">MATRIX</span>
                <span className="hlv-tele-v">23 INDIC LANGUAGES</span>
              </div>
              <div className="hlv-tele-stat">
                <span className="hlv-tele-k">BUFFER</span>
                <span className="hlv-tele-v">VOLATILE MEMORY</span>
              </div>
            </div>
          </div>
        </div>
      ) : (
        <>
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

          {errorBanner}

          <TranscriptDisplay
            history={history}
            interimTranscript={interimTranscript}
            streamingReply={streamingReply}
            fallbackNotice={fallbackNotice}
          />

          {controlButtons}
        </>
      )}
    </section>
  );
}
