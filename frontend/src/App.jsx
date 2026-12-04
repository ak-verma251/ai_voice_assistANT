import React, { useState } from "react";
import { VoiceAssistant } from "./voice-assistant/index.js";

export default function App() {
  const [authToken, setAuthToken] = useState("");
  const [userRole, setUserRole] = useState("GUEST");
  const [showAuthModal, setShowAuthModal] = useState(false);

  const authToggleControl = (
    <button
      type="button"
      className={`hlv-icon-btn ${authToken.trim() ? "hlv-icon-btn-active" : ""}`}
      onClick={() => setShowAuthModal((prev) => !prev)}
      title="Optional session authorization token"
      aria-expanded={showAuthModal}
    >
      {authToken.trim() ? "AUTH LINKED" : "ACCESS"}
    </button>
  );

  return (
    <div className="hlv-app-viewport">
      <VoiceAssistant
        layout="jarvis"
        authToken={authToken.trim() || null}
        userRole={userRole}
        pageContext={{ route: "/", interface: "jarvis_hud" }}
        headerSlot={authToggleControl}
      />

      {showAuthModal && (
        <div className="hlv-auth-popover" role="dialog" aria-label="Optional session authorization token">
          <div className="hlv-auth-head">
            <span>SESSION AUTHORIZATION TOKEN</span>
            <button
              type="button"
              className="hlv-icon-btn"
              onClick={() => setShowAuthModal(false)}
              aria-label="Close access token dialog"
            >
              ✕
            </button>
          </div>
          <label htmlFor="hlv-jwt-input" className="hlv-auth-label">
            Optional Signed Bearer Token (leave empty for standard guest access)
          </label>
          <input
            id="hlv-jwt-input"
            type="password"
            value={authToken}
            onChange={(e) => {
              setAuthToken(e.target.value);
              setUserRole(e.target.value.trim() ? "AUTHENTICATED" : "GUEST");
            }}
            placeholder="Paste signed bearer token..."
            className="hlv-auth-input"
          />
        </div>
      )}
    </div>
  );
}
