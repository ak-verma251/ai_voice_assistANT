import React from "react";
import { useVoiceAssistant } from "../hooks/useVoiceAssistant.js";
import "../styles/voiceAssistant.css";
import ConversationPanel from "./ConversationPanel.jsx";
import VoiceButton from "./VoiceButton.jsx";

/**
 * Drop-in HunarLink Real-Time Multilingual Voice Assistant widget.
 * Supports `layout="floating"` (compact launcher + panel) and `layout="jarvis"` (full-page scientific HUD).
 * Never requests microphone permissions until the user clicks Start Conversation or the Acoustic Core.
 */
export default function VoiceAssistant({
  wsUrl,
  authToken = null,
  userRole = "GUEST",
  pageContext = null,
  initialLanguage = "auto",
  initialSpeaker = null,
  position = "bottom-left",
  layout = "floating",
  headerSlot = null,
  nativeFallbackConfig = {}
}) {
  const assistant = useVoiceAssistant({
    wsUrl,
    authToken,
    pageContext,
    initialLanguage,
    initialSpeaker,
    nativeFallbackConfig
  });

  const isJarvisLayout = layout === "jarvis";
  const showPanel = isJarvisLayout || assistant.isOpen;

  return (
    <div className={`hlv-root ${isJarvisLayout ? "hlv-root-jarvis" : ""}`}>
      {!isJarvisLayout && (
        <VoiceButton
          isOpen={assistant.isOpen}
          assistantPhase={assistant.assistantPhase}
          position={position}
          onClick={assistant.togglePanel}
        />
      )}

      {showPanel && (
        <ConversationPanel
          variant={isJarvisLayout ? "jarvis" : "floating"}
          position={position}
          assistantPhase={assistant.assistantPhase}
          connectionStatus={assistant.connectionStatus}
          sessionInfo={assistant.sessionInfo}
          processingStage={assistant.processingStage}
          activeToolName={assistant.activeToolName}
          isCapturing={assistant.isCapturing}
          isMuted={assistant.isMuted}
          permissionState={assistant.permissionState}
          inputLevel={assistant.inputLevel}
          isSpeaking={assistant.isSpeaking}
          fallbackNotice={assistant.fallbackNotice}
          preferredLanguage={assistant.preferredLanguage}
          selectedSpeaker={assistant.selectedSpeaker}
          history={assistant.history}
          interimTranscript={assistant.interimTranscript}
          streamingReply={assistant.streamingReply}
          errorMessage={assistant.errorMessage}
          userRole={userRole}
          headerSlot={headerSlot}
          onClose={assistant.closePanel}
          onStartConversation={assistant.startConversation}
          onStopConversation={assistant.stopConversation}
          onFinishTurn={assistant.finishSpeakingTurn}
          onToggleMute={assistant.toggleMute}
          onInterrupt={assistant.interruptAssistant}
          onReconnect={assistant.reconnect}
          onChangeLanguage={assistant.changeLanguage}
          onChangeSpeaker={assistant.changeSpeaker}
          onDismissError={assistant.dismissError}
          onClearHistory={assistant.clearHistory}
        />
      )}
    </div>
  );
}
