"""Voice Activity Detection (VAD) & Barge-In speech onset detector."""

from __future__ import annotations

import array
import math
from pydantic import BaseModel

from .audio_capture_protocol import SAMPLE_WIDTH_BYTES


def compute_pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute root-mean-square amplitude of signed 16-bit mono PCM bytes."""
    if not pcm_bytes or len(pcm_bytes) < SAMPLE_WIDTH_BYTES:
        return 0.0
    usable = len(pcm_bytes) - (len(pcm_bytes) % SAMPLE_WIDTH_BYTES)
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    if not samples:
        return 0.0
    sum_sq = 0
    for s in samples:
        sum_sq += s * s
    return math.sqrt(sum_sq / len(samples))


class VADDecision(BaseModel):
    """Per-frame speech activity and barge-in status."""

    rms: float
    is_speech_frame: bool
    speech_active: bool
    barge_in_triggered: bool = False
    silence_eot_triggered: bool = False


class VADManager:
    """Coordinates local RMS speech-onset barge-in detection and server VAD signals."""

    def __init__(
        self,
        *,
        rms_speech_threshold: float = 650.0,
        barge_in_consecutive_frames: int = 2,
        silence_eot_ms: float = 1100.0,
    ) -> None:
        self._rms_threshold = rms_speech_threshold
        self._barge_in_min_frames = max(1, barge_in_consecutive_frames)
        self._silence_eot_ms = silence_eot_ms

        self._consecutive_speech_frames = 0
        self._consecutive_silence_ms = 0.0
        self._speech_active = False
        self._server_vad_active = False

    def notify_server_vad_start(self) -> None:
        self._server_vad_active = True
        self._speech_active = True
        self._consecutive_silence_ms = 0.0

    def notify_server_vad_end(self) -> None:
        self._server_vad_active = False
        self._speech_active = False

    def reset_turn(self) -> None:
        self._consecutive_speech_frames = 0
        self._consecutive_silence_ms = 0.0
        self._speech_active = False
        self._server_vad_active = False

    def process_frame(
        self,
        pcm_bytes: bytes,
        *,
        duration_ms: float,
        assistant_is_speaking: bool,
    ) -> VADDecision:
        """Analyze one PCM frame for speech activity, barge-in onset, and silence EOT."""
        rms = compute_pcm16_rms(pcm_bytes)
        is_speech = rms >= self._rms_threshold

        barge_in = False
        silence_eot = False

        if is_speech:
            self._consecutive_speech_frames += 1
            self._consecutive_silence_ms = 0.0
            if not self._speech_active and self._consecutive_speech_frames >= self._barge_in_min_frames:
                self._speech_active = True
            if assistant_is_speaking and self._consecutive_speech_frames >= self._barge_in_min_frames:
                barge_in = True
        else:
            self._consecutive_speech_frames = 0
            if self._speech_active and not self._server_vad_active:
                self._consecutive_silence_ms += max(0.0, duration_ms)
                if self._consecutive_silence_ms >= self._silence_eot_ms:
                    silence_eot = True
                    self._speech_active = False
                    self._consecutive_silence_ms = 0.0

        return VADDecision(
            rms=round(rms, 2),
            is_speech_frame=is_speech,
            speech_active=self._speech_active or self._server_vad_active,
            barge_in_triggered=barge_in,
            silence_eot_triggered=silence_eot,
        )
