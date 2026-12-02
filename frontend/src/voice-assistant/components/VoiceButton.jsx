import React from "react";

export default function VoiceButton({
  isOpen,
  assistantPhase,
  position = "bottom-left",
  onClick
}) {
  const posClass = position === "bottom-right" ? "hlv-pos-right" : "hlv-pos-left";
  const active = assistantPhase !== "idle" && assistantPhase !== "error";

  const statusLabel =
    assistantPhase === "listening"
      ? "Listening..."
      : assistantPhase === "thinking"
      ? "Thinking..."
      : assistantPhase === "speaking"
      ? "Speaking..."
      : assistantPhase === "connecting"
      ? "Connecting..."
      : "Voice Assistant";

  return (
    <button
      type="button"
      onClick={onClick}
      className={`hlv-fab ${posClass} ${active ? "hlv-fab-active" : ""} hlv-phase-${assistantPhase}`}
      aria-label={isOpen ? "Toggle HunarLink Voice Assistant panel" : "Open HunarLink Voice Assistant"}
      aria-expanded={isOpen}
    >
      <span className="hlv-fab-icon" aria-hidden="true">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
          <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
          <line x1="12" y1="19" x2="12" y2="22" />
        </svg>
      </span>
      <span className="hlv-fab-label">{statusLabel}</span>
    </button>
  );
}
