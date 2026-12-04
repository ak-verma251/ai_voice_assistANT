import React from "react";

const BAR_WEIGHTS = [
  0.28, 0.42, 0.65, 0.52, 0.84, 0.72, 0.96, 0.88, 1.0,
  0.91, 0.79, 0.95, 0.68, 0.82, 0.56, 0.62, 0.44, 0.32
];

export default function AudioVisualizer({ phase = "idle", inputLevel = 0, isMuted = false }) {
  const normalized = isMuted ? 0 : Math.min(1, Math.max(0, inputLevel * 8));

  return (
    <div
      className={`hlv-visualizer hlv-vis-${phase}`}
      role="img"
      aria-label={`Audio level visualizer (${phase})`}
    >
      {BAR_WEIGHTS.map((weight, idx) => {
        let heightPct = 22;
        if (phase === "listening" && !isMuted) {
          heightPct = Math.round(24 + normalized * weight * 74);
        } else if (phase === "speaking") {
          heightPct = Math.round(32 + weight * 60);
        } else if (phase === "thinking" || phase === "connecting") {
          heightPct = Math.round(26 + weight * 32);
        }
        return (
          <span
            key={idx}
            className="hlv-vis-bar"
            style={{
              height: `${heightPct}%`,
              animationDelay: `${idx * 90}ms`
            }}
          />
        );
      })}
    </div>
  );
}
