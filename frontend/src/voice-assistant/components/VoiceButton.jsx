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
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="9.5" strokeDasharray="10 4 4 4" />
          <circle cx="12" cy="12" r="5" />
          <circle cx="12" cy="12" r="1.8" fill="currentColor" />
        </svg>
      </span>
      <span className="hlv-fab-label">{statusLabel}</span>
    </button>
  );
}
