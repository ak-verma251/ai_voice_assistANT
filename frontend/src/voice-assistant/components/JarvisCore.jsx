import React from "react";

const RADIAL_BAR_COUNT = 24;
const TICK_COUNT = 36;

const CORE_META = {
  idle: { tag: "STANDBY", action: "ENGAGE" },
  connecting: { tag: "HANDSHAKE", action: "LINKING" },
  listening: { tag: "RX CAPTURE", action: "LISTENING" },
  thinking: { tag: "ANALYSIS", action: "COMPUTING" },
  speaking: { tag: "TX OUTPUT", action: "SPEAKING" },
  error: { tag: "FAULT", action: "RETRY" }
};

function round2(val) {
  return Math.round(val * 100) / 100;
}

export default function JarvisCore({
  phase = "idle",
  processingStage = null,
  inputLevel = 0,
  isCapturing = false,
  isMuted = false,
  isSpeaking = false,
  onStartConversation,
  onInterrupt,
  onReconnect,
  onFinishTurn
}) {
  const meta = CORE_META[phase] || CORE_META.idle;
  const normalized = isMuted ? 0 : Math.min(1, Math.max(0, inputLevel * 8));
  const rmsPct = Math.round(normalized * 100);

  let statusTag = meta.tag;
  let actionLabel = meta.action;
  if (phase === "listening" && isMuted) {
    statusTag = "RX MUTED";
    actionLabel = "MUTED";
  } else if (phase === "thinking" && processingStage === "synthesizing") {
    statusTag = "SYNTHESIS";
    actionLabel = "ENCODING";
  }

  const handleCoreClick = () => {
    if (isSpeaking || phase === "thinking") {
      onInterrupt?.("user_cancel");
    } else if (isCapturing) {
      onFinishTurn?.();
    } else if (phase === "error" && onReconnect) {
      onReconnect();
    } else {
      onStartConversation?.();
    }
  };

  const coreAriaLabel =
    isSpeaking || phase === "thinking"
      ? "Interrupt HunarSathi voice response"
      : isCapturing
      ? "Send current voice turn"
      : "Start voice conversation with HunarSathi";

  return (
    <div className={`hlv-core-stage hlv-core-${phase}`}>
      <div className="hlv-hud-corner hlv-corner-tl">
        <span className="hlv-corner-k">AUDIO BUS</span>
        <span className="hlv-corner-v">16.0 kHz PCM16</span>
      </div>
      <div className="hlv-hud-corner hlv-corner-tr">
        <span className="hlv-corner-k">SIGNAL RMS</span>
        <span className="hlv-corner-v">{String(rmsPct).padStart(2, "0")}%</span>
      </div>
      <div className="hlv-hud-corner hlv-corner-bl">
        <span className="hlv-corner-k">DUPLEX FRAME</span>
        <span className="hlv-corner-v">80 ms HLVA-v1</span>
      </div>
      <div className="hlv-hud-corner hlv-corner-br">
        <span className="hlv-corner-k">PRIVACY</span>
        <span className="hlv-corner-v">ZERO AUDIO STORED</span>
      </div>

      <div className="hlv-core-orbital">
        <svg
          className="hlv-core-svg"
          viewBox="0 0 280 280"
          aria-hidden="true"
        >
          <defs>
            <radialGradient id="hlvCoreGlow" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="currentColor" stopOpacity="0.34" />
              <stop offset="62%" stopColor="currentColor" stopOpacity="0.08" />
              <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
            </radialGradient>
          </defs>

          <circle cx="140" cy="140" r="118" fill="url(#hlvCoreGlow)" />

          {/* Outer precision degree calibration ticks */}
          <g className="hlv-core-ticks">
            {Array.from({ length: TICK_COUNT }, (_, idx) => {
              const deg = idx * (360 / TICK_COUNT);
              const rad = (deg * Math.PI) / 180;
              const isMajor = idx % 3 === 0;
              const r1 = isMajor ? 120 : 124;
              const r2 = 130;
              return (
                <line
                  key={idx}
                  x1={round2(140 + r1 * Math.cos(rad))}
                  y1={round2(140 + r1 * Math.sin(rad))}
                  x2={round2(140 + r2 * Math.cos(rad))}
                  y2={round2(140 + r2 * Math.sin(rad))}
                  className={isMajor ? "hlv-tick-major" : "hlv-tick-minor"}
                />
              );
            })}
          </g>

          {/* Counter-rotating orbital telemetry arcs */}
          <circle
            cx="140"
            cy="140"
            r="112"
            fill="none"
            className="hlv-core-ring-outer"
            strokeDasharray="48 16 14 16 68 20"
          />
          <circle
            cx="140"
            cy="140"
            r="98"
            fill="none"
            className="hlv-core-ring-inner"
            strokeDasharray="24 12 8 12"
          />
          <circle
            cx="140"
            cy="140"
            r="68"
            fill="none"
            className="hlv-core-ring-base"
          />

          {/* Live 24-blade radial acoustic spectrum */}
          <g className="hlv-core-spectrum">
            {Array.from({ length: RADIAL_BAR_COUNT }, (_, idx) => {
              const deg = idx * (360 / RADIAL_BAR_COUNT) - 90;
              const rad = (deg * Math.PI) / 180;
              const wave = 0.5 + 0.5 * Math.sin(idx * 0.9);
              let bladeLen = 6 + wave * 5;
              if (phase === "listening" && !isMuted) {
                bladeLen = 7 + (0.28 + normalized * 0.95) * wave * 20;
              } else if (phase === "speaking") {
                bladeLen = 9 + wave * 20;
              } else if (phase === "thinking" || phase === "connecting") {
                bladeLen = 8 + wave * 12;
              }
              const r1 = 72;
              const r2 = r1 + bladeLen;
              return (
                <line
                  key={idx}
                  x1={round2(140 + r1 * Math.cos(rad))}
                  y1={round2(140 + r1 * Math.sin(rad))}
                  x2={round2(140 + r2 * Math.cos(rad))}
                  y2={round2(140 + r2 * Math.sin(rad))}
                  className="hlv-radial-blade"
                />
              );
            })}
          </g>
        </svg>

        <button
          type="button"
          className="hlv-core-center-btn"
          onClick={handleCoreClick}
          aria-label={coreAriaLabel}
        >
          <span className="hlv-core-subtag">{statusTag}</span>
          <span className="hlv-core-icon" aria-hidden="true">
            <svg
              width="24"
              height="24"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
              <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
              <line x1="12" y1="19" x2="12" y2="22" />
            </svg>
          </span>
          <span className="hlv-core-action">{actionLabel}</span>
        </button>
      </div>
    </div>
  );
}
