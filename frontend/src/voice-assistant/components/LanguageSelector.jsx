import React from "react";
import {
  PRIMARY_FOCUS_CODES,
  PRIORITY_LANGUAGES,
  SCHEDULED_LANGUAGES,
  getLanguageConfig,
  getSpeakersForLanguage
} from "../config/languages.js";

export default function LanguageSelector({
  preferredLanguage = "auto",
  selectedSpeaker = null,
  onChangeLanguage,
  onChangeSpeaker,
  disabled = false
}) {
  const speakers = getSpeakersForLanguage(preferredLanguage);
  const focusLanguages = PRIORITY_LANGUAGES.filter((l) => l.focusPrimary);
  const otherPriorityLanguages = PRIORITY_LANGUAGES.filter((l) => !l.focusPrimary);

  return (
    <div className="hlv-lang-wrap">
      <div className="hlv-focus-chips" role="group" aria-label="Primary focus languages">
        <button
          type="button"
          className={`hlv-focus-chip ${preferredLanguage === "auto" ? "active" : ""}`}
          disabled={disabled}
          onClick={() => onChangeLanguage?.("auto")}
        >
          Auto
        </button>
        {PRIMARY_FOCUS_CODES.map((code) => {
          const entry = getLanguageConfig(code);
          if (!entry) return null;
          return (
            <button
              key={code}
              type="button"
              className={`hlv-focus-chip ${preferredLanguage === code ? "active" : ""}`}
              disabled={disabled}
              title={`${entry.name} (${entry.code})`}
              onClick={() => onChangeLanguage?.(code)}
            >
              {entry.nativeName} · {entry.name}
            </button>
          );
        })}
      </div>

      <div className={`hlv-lang-bar ${speakers.length === 0 ? "hlv-lang-bar-single" : ""}`}>
        <div className="hlv-select-group">
          <label htmlFor="hlv-lang-select" className="hlv-label">
            Language
          </label>
          <select
            id="hlv-lang-select"
            className="hlv-select"
            value={preferredLanguage}
            disabled={disabled}
            onChange={(e) => onChangeLanguage?.(e.target.value)}
          >
            <option value="auto">Auto Detect</option>
            <optgroup label="Primary Focus (Kashmiri, Urdu, Dogri, Punjabi)">
              {focusLanguages.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.name} ({l.nativeName})
                </option>
              ))}
            </optgroup>
            <optgroup label="Other Priority Languages">
              {otherPriorityLanguages.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.name} ({l.nativeName})
                </option>
              ))}
            </optgroup>
            <optgroup label="All Indian Scheduled Languages">
              {SCHEDULED_LANGUAGES.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.name} ({l.nativeName})
                </option>
              ))}
            </optgroup>
          </select>
        </div>

        {speakers.length > 0 && (
          <div className="hlv-select-group">
            <label htmlFor="hlv-voice-select" className="hlv-label">
              Voice
            </label>
            <select
              id="hlv-voice-select"
              className="hlv-select"
              value={selectedSpeaker || speakers[0].id}
              disabled={disabled}
              onChange={(e) => onChangeSpeaker?.(e.target.value)}
            >
              {speakers.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>
    </div>
  );
}
