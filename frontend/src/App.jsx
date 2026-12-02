import React, { useState } from "react";
import { VoiceAssistant } from "./voice-assistant/index.js";

export default function App() {
  const [authToken, setAuthToken] = useState("");
  const [userRole, setUserRole] = useState("GUEST");

  return (
    <div style={{ maxWidth: "820px", margin: "40px auto", padding: "0 20px", fontFamily: "system-ui, sans-serif" }}>
      <h1 style={{ color: "#0f2f21", marginBottom: "8px" }}>HunarLink Voice Assistant Integration Host</h1>
      <p style={{ color: "#4c5e54", marginBottom: "24px", lineHeight: 1.5 }}>
        Standalone host demonstrating the drop-in <code>&lt;VoiceAssistant /&gt;</code> widget backed by{" "}
        <code>WS /api/v1/voice/ws</code>. Microphone capture only starts on explicit user click.
      </p>

      <div style={{ padding: "18px", borderRadius: "14px", border: "1px solid #dce4de", background: "#faf8f2" }}>
        <label style={{ display: "block", fontSize: "0.82rem", fontWeight: 700, marginBottom: "6px" }}>
          Optional Signed Bearer JWT (leave blank for Guest browsing mode)
        </label>
        <input
          type="password"
          value={authToken}
          onChange={(e) => {
            setAuthToken(e.target.value);
            setUserRole(e.target.value.trim() ? "AUTHENTICATED" : "GUEST");
          }}
          placeholder="Paste optional HunarLink Voice JWT..."
          style={{ width: "100%", padding: "8px 10px", borderRadius: "8px", border: "1px solid #cbd5ce", boxSizing: "border-box" }}
        />
      </div>

      <VoiceAssistant
        authToken={authToken.trim() || null}
        userRole={userRole}
        pageContext={{ route: "/", preview: true }}
        position="bottom-left"
      />
    </div>
  );
}
