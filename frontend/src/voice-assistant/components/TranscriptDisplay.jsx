import React, { useEffect, useRef } from "react";
import { isRtlLanguage } from "../config/languages.js";

export default function TranscriptDisplay({
  history = [],
  interimTranscript = "",
  streamingReply = null,
  fallbackNotice = ""
}) {
  const endRef = useRef(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [history.length, interimTranscript, streamingReply?.text]);

  const isEmpty = history.length === 0 && !interimTranscript && !streamingReply;

  return (
    <div className="hlv-transcript-scroll" aria-label="Voice conversation transcript">
      {isEmpty && (
        <div className="hlv-empty-state">
          <div className="hlv-empty-reticle" aria-hidden="true">
            <svg width="46" height="46" viewBox="0 0 48 48" fill="none" stroke="currentColor" strokeWidth="1.5">
              <circle cx="24" cy="24" r="20" strokeDasharray="10 5" opacity="0.55" />
              <circle cx="24" cy="24" r="12" opacity="0.8" />
              <circle cx="24" cy="24" r="3" fill="currentColor" />
            </svg>
          </div>
          <p className="hlv-empty-title">Adaab / Sat Sri Akaal</p>
          <p className="hlv-empty-sub">Tap Start Conversation to speak.</p>
        </div>
      )}

      {history.map((item) => {
        const rtl = isRtlLanguage(item.languageCode, item.text);
        return (
          <div key={item.id} className={`hlv-msg hlv-msg-${item.role}`}>
            <div className="hlv-msg-meta">
              <span className="hlv-msg-sender">
                {item.role === "user" ? "You" : item.role === "assistant" ? "HunarSathi" : "System"}
              </span>
              {item.languageCode && <span className="hlv-lang-tag">{item.languageCode}</span>}
              {item.interrupted && <span className="hlv-int-tag">Interrupted</span>}
            </div>
            <div className="hlv-msg-body" dir={rtl ? "rtl" : "auto"}>
              {item.text}
            </div>
            {item.requiresConfirmation && (
              <div className="hlv-confirm-hint">
                Speak <strong>&ldquo;Yes, confirm&rdquo;</strong> to submit or <strong>&ldquo;No, cancel&rdquo;</strong> to stop.
              </div>
            )}
          </div>
        );
      })}

      {interimTranscript && (
        <div className="hlv-msg hlv-msg-user hlv-msg-interim">
          <div className="hlv-msg-meta">
            <span className="hlv-msg-sender">Listening...</span>
          </div>
          <div className="hlv-msg-body" dir={isRtlLanguage(null, interimTranscript) ? "rtl" : "auto"}>
            {interimTranscript}
          </div>
        </div>
      )}

      {streamingReply && streamingReply.text && (
        <div className="hlv-msg hlv-msg-assistant hlv-msg-streaming">
          <div className="hlv-msg-meta">
            <span className="hlv-msg-sender">HunarSathi</span>
            {streamingReply.languageCode && (
              <span className="hlv-lang-tag">{streamingReply.languageCode}</span>
            )}
          </div>
          <div
            className="hlv-msg-body"
            dir={isRtlLanguage(streamingReply.languageCode, streamingReply.text) ? "rtl" : "auto"}
          >
            {streamingReply.text}
          </div>
        </div>
      )}

      {fallbackNotice && (
        <div className="hlv-fallback-notice" role="status">
          {fallbackNotice}
        </div>
      )}

      <div ref={endRef} />
    </div>
  );
}
