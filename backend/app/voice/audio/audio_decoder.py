"""Decoder and protocol verifier for incoming WebSocket audio frames."""

from __future__ import annotations

import struct
from typing import Optional

from pydantic import BaseModel

from ..schemas.events import AudioChunkEvent
from .audio_capture_protocol import (
    BINARY_FRAME_MAGIC,
    BINARY_HEADER_FORMAT,
    BINARY_HEADER_SIZE,
    MAX_FRAME_BYTES,
    PROTOCOL_VERSION,
    SUPPORTED_SAMPLE_RATES,
    AudioCaptureSpec,
    AudioCodecId,
    AudioProtocolError,
    validate_pcm_s16le_bytes,
)
from .audio_encoder import decode_b64, resample_pcm16_linear


class DecodedAudioFrame(BaseModel):
    """Validated PCM16 audio frame ready for VAD and Sarvam STT streaming."""

    pcm_bytes: bytes
    sample_rate: int
    seq: int
    framing: str
    duration_ms: float


class AudioDecoder:
    """Parses binary (`hlva_v1` / `raw_pcm`) or base64 JSON `audio.chunk` frames."""

    def __init__(self, spec: AudioCaptureSpec, *, max_frame_bytes: int = MAX_FRAME_BYTES) -> None:
        self._spec = spec
        self._max_frame_bytes = max_frame_bytes
        self._raw_seq = 0

    def update_spec(self, spec: AudioCaptureSpec) -> None:
        self._spec = spec

    def decode_binary_frame(self, raw_bytes: bytes) -> DecodedAudioFrame:
        """Decode a WebSocket binary frame according to negotiated `binary_framing`."""
        if not raw_bytes:
            raise AudioProtocolError("Received empty binary audio frame.", code="empty_audio_chunk")

        if self._spec.binary_framing == "hlva_v1":
            if len(raw_bytes) <= BINARY_HEADER_SIZE:
                raise AudioProtocolError(
                    "Binary audio frame shorter than required HLVA header.",
                    code="malformed_audio_frame",
                )
            magic, version, codec_id, _flags, seq, sample_rate = struct.unpack(
                BINARY_HEADER_FORMAT, raw_bytes[:BINARY_HEADER_SIZE]
            )
            if magic != BINARY_FRAME_MAGIC:
                raise AudioProtocolError(
                    "Binary frame missing HLVA magic header; do not send raw unframed bytes without negotiating raw_pcm.",
                    code="invalid_frame_magic",
                )
            if version != PROTOCOL_VERSION:
                raise AudioProtocolError(
                    f"Unsupported audio protocol version {version}.",
                    code="unsupported_protocol_version",
                )
            if codec_id != int(AudioCodecId.PCM_S16LE):
                raise AudioProtocolError(
                    f"Unsupported binary audio codec_id={codec_id}.",
                    code="unsupported_audio_codec",
                )
            if sample_rate not in SUPPORTED_SAMPLE_RATES:
                raise AudioProtocolError(
                    f"Unsupported binary audio sample_rate={sample_rate}.",
                    code="unsupported_sample_rate",
                )
            pcm_bytes = raw_bytes[BINARY_HEADER_SIZE:]
        else:
            pcm_bytes = raw_bytes
            sample_rate = self._spec.sample_rate
            seq = self._raw_seq
            self._raw_seq += 1

        sample_count, _ = validate_pcm_s16le_bytes(pcm_bytes, max_bytes=self._max_frame_bytes)
        if sample_rate != self._spec.sample_rate:
            pcm_bytes = resample_pcm16_linear(pcm_bytes, sample_rate, self._spec.sample_rate)
            sample_rate = self._spec.sample_rate
            sample_count = len(pcm_bytes) // 2

        duration_ms = (sample_count / sample_rate) * 1000.0
        return DecodedAudioFrame(
            pcm_bytes=pcm_bytes,
            sample_rate=sample_rate,
            seq=seq,
            framing=self._spec.binary_framing,
            duration_ms=duration_ms,
        )

    def decode_json_chunk(self, event: AudioChunkEvent) -> DecodedAudioFrame:
        """Decode base64 JSON `audio.chunk` event into normalized PCM16 frame."""
        pcm_bytes = decode_b64(event.audio_b64)
        sample_count, _ = validate_pcm_s16le_bytes(pcm_bytes, max_bytes=self._max_frame_bytes)
        sample_rate: int = event.sample_rate
        if sample_rate != self._spec.sample_rate:
            pcm_bytes = resample_pcm16_linear(pcm_bytes, sample_rate, self._spec.sample_rate)
            sample_rate = self._spec.sample_rate
            sample_count = len(pcm_bytes) // 2
        duration_ms = (sample_count / sample_rate) * 1000.0
        return DecodedAudioFrame(
            pcm_bytes=pcm_bytes,
            sample_rate=sample_rate,
            seq=event.seq,
            framing="json_b64",
            duration_ms=duration_ms,
        )
