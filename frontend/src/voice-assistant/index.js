/**
 * HunarLink Real-Time Multilingual Voice Assistant — Drop-In Module Exports
 */

export { default as VoiceAssistant } from "./components/VoiceAssistant.jsx";
export { default as VoiceButton } from "./components/VoiceButton.jsx";
export { default as VoiceWaveform } from "./components/VoiceWaveform.jsx";
export { default as ConversationPanel } from "./components/ConversationPanel.jsx";
export { default as LanguageSelector } from "./components/LanguageSelector.jsx";
export { default as AudioVisualizer } from "./components/AudioVisualizer.jsx";
export { default as TranscriptDisplay } from "./components/TranscriptDisplay.jsx";
export { default as JarvisCore } from "./components/JarvisCore.jsx";

export { useVoiceAssistant } from "./hooks/useVoiceAssistant.js";
export { useVoiceConnection } from "./hooks/useVoiceConnection.js";
export { useAudioCapture } from "./hooks/useAudioCapture.js";
export { useAudioPlayback } from "./hooks/useAudioPlayback.js";

export { VoiceSocketClient } from "./services/voiceSocket.js";
export {
  INITIAL_SESSION_STATE,
  deriveAssistantPhase,
  voiceSessionReducer
} from "./services/sessionState.js";
export {
  PRIORITY_LANGUAGES,
  SCHEDULED_LANGUAGES,
  ALL_SUPPORTED_LANGUAGES,
  SARVAM_SPEAKERS_BY_LANG,
  getLanguageConfig,
  getSpeakersForLanguage
} from "./config/languages.js";
export { DEFAULT_VOICE_CONFIG } from "./config/voiceConfig.js";
