import React from "react";
import AudioVisualizer from "./AudioVisualizer.jsx";

const PHASE_COPY = {
  idle: { title: "Ready to speak", badge: "Ready" },
  connecting: { title: "Connecting...", badge: "Connecting" },
  listening: { title: "Speak naturally", badge: "Listening" },
  thinking: { title: "Finding an answer...", badge: "Thinking" },
  speaking: { title: "Playing response", badge: "Speaking" },
  error: { title: "Connection interrupted", badge: "Offline" }
};

export default function VoiceWaveform({
  phase = "idle",
  processingStage = null,
  inputLevel = 0,
  isMuted = false
}) {
  const meta = PHASE_COPY[phase] || PHASE_COPY.idle;
  let detail = meta.title;
  if (phase === "listening" && isMuted) {
    detail = "Microphone muted";
  } else if (phase === "thinking" && processingStage === "synthesizing") {
    detail = "Preparing voice...";
  }

  return (
    <div className={`hlv-waveform-strip hlv-wf-${phase}`} aria-live="polite">
      <div className="hlv-wf-left">
        <span className={`hlv-status-dot hlv-dot-${phase}`} />
        <div>
          <div className="hlv-wf-badge">{isMuted && phase === "listening" ? "Muted" : meta.badge}</div>
          <div className="hlv-wf-detail">{detail}</div>
        </div>
      </div>
      <AudioVisualizer phase={phase} inputLevel={inputLevel} isMuted={isMuted} />
    </div>
  );
}
