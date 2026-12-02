"""Documented wire protocol and validation rules for live audio transport."""

from __future__ import annotations

import struct
from enum import IntEnum
from typing import Literal, Tuple

from pydantic import BaseModel

# 16-byte little-endian binary uplink frame header:
#   magic (4B = "HLVA") | version (1B = 1) | codec_id (1B) | flags (2B) | seq (4B) | sample_rate (4B)
BINARY_FRAME_MAGIC = b"HLVA"
BINARY_HEADER_FORMAT = "<4sBBHII"
BINARY_HEADER_SIZE = struct.calcsize(BINARY_HEADER_FORMAT)
PROTOCOL_VERSION = 1

SUPPORTED_SAMPLE_RATES = (8000, 16000)
DEFAULT_SAMPLE_RATE = 16000
DEFAULT_CHANNELS = 1
SAMPLE_WIDTH_BYTES = 2  # Signed 16-bit little-endian PCM (pcm_s16le / linear16)
DEFAULT_CHUNK_DURATION_MS = 80
MAX_FRAME_BYTES = 32_768


class AudioCodecId(IntEnum):
    """Numeric codec IDs carried inside `hlva_v1` binary frames."""

    PCM_S16LE = 1


class AudioProtocolError(ValueError):
    """Raised when incoming audio frames violate protocol, alignment, or codec constraints."""

    def __init__(self, message: str, *, code: str = "invalid_audio_format") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class AudioCaptureSpec(BaseModel):
    """Negotiated audio capture parameters for a WebSocket voice session."""

    sample_rate: Literal[8000, 16000] = DEFAULT_SAMPLE_RATE
    channels: Literal[1] = 1
    encoding: Literal["linear16", "pcm_s16le"] = "linear16"
    binary_framing: Literal["hlva_v1", "raw_pcm"] = "hlva_v1"
    chunk_duration_ms: int = DEFAULT_CHUNK_DURATION_MS
    max_frame_bytes: int = MAX_FRAME_BYTES

    def expected_chunk_bytes(self) -> int:
        return int(self.sample_rate * (self.chunk_duration_ms / 1000.0) * SAMPLE_WIDTH_BYTES * self.channels)


def validate_pcm_s16le_bytes(
    pcm_bytes: bytes,
    *,
    max_bytes: int = MAX_FRAME_BYTES,
) -> Tuple[int, float]:
    """Validate non-empty, 16-bit aligned mono PCM bytes and return (sample_count, duration_ms @16k default)."""
    if not pcm_bytes:
        raise AudioProtocolError("Audio chunk payload is empty.", code="empty_audio_chunk")
    if len(pcm_bytes) > max_bytes:
        raise AudioProtocolError(
            f"Audio chunk size {len(pcm_bytes)} exceeds limit of {max_bytes} bytes.",
            code="audio_chunk_too_large",
        )
    if len(pcm_bytes) % SAMPLE_WIDTH_BYTES != 0:
        raise AudioProtocolError(
            f"PCM16 audio payload byte length ({len(pcm_bytes)}) must be even.",
            code="unaligned_pcm_frame",
        )
    sample_count = len(pcm_bytes) // SAMPLE_WIDTH_BYTES
    return sample_count, (sample_count / DEFAULT_SAMPLE_RATE) * 1000.0
