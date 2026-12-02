"""Audio encoding helpers (HLVA binary framing, WAV wrapping, linear resampling, base64)."""

from __future__ import annotations

import array
import base64
import io
import struct
import wave

from .audio_capture_protocol import (
    BINARY_FRAME_MAGIC,
    BINARY_HEADER_FORMAT,
    DEFAULT_CHANNELS,
    DEFAULT_SAMPLE_RATE,
    PROTOCOL_VERSION,
    SAMPLE_WIDTH_BYTES,
    SUPPORTED_SAMPLE_RATES,
    AudioCodecId,
    AudioProtocolError,
    validate_pcm_s16le_bytes,
)


def encode_hlva_frame(
    pcm_bytes: bytes,
    *,
    seq: int = 0,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    codec_id: AudioCodecId = AudioCodecId.PCM_S16LE,
    flags: int = 0,
) -> bytes:
    """Pack raw PCM16 bytes with a 16-byte `hlva_v1` binary header."""
    if sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise AudioProtocolError(
            f"Unsupported sample_rate={sample_rate}; expected {SUPPORTED_SAMPLE_RATES}.",
            code="unsupported_sample_rate",
        )
    validate_pcm_s16le_bytes(pcm_bytes)
    header = struct.pack(
        BINARY_HEADER_FORMAT,
        BINARY_FRAME_MAGIC,
        PROTOCOL_VERSION,
        int(codec_id),
        flags & 0xFFFF,
        seq & 0xFFFFFFFF,
        sample_rate & 0xFFFFFFFF,
    )
    return header + pcm_bytes


def pcm16_to_wav_bytes(
    pcm_bytes: bytes,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = DEFAULT_CHANNELS,
) -> bytes:
    """Wrap raw signed 16-bit little-endian PCM bytes in a standard RIFF/WAVE header."""
    if len(pcm_bytes) % (SAMPLE_WIDTH_BYTES * channels) != 0:
        raise AudioProtocolError("PCM payload length is misaligned with sample width/channels.")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(SAMPLE_WIDTH_BYTES)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def wav_bytes_to_pcm16(wav_bytes: bytes) -> tuple[bytes, int, int]:
    """Extract (pcm_bytes, sample_rate, channels) from a 16-bit PCM WAV container."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            if sampwidth != SAMPLE_WIDTH_BYTES:
                raise AudioProtocolError(
                    f"Unsupported WAV sample width {sampwidth} bytes (expected 2).",
                    code="unsupported_wav_width",
                )
            pcm = wf.readframes(wf.getnframes())
            return pcm, sample_rate, channels
    except wave.Error as exc:
        raise AudioProtocolError(f"Invalid WAV container: {exc}", code="invalid_wav") from exc


def resample_pcm16_linear(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Resample mono Int16 PCM using linear interpolation (Python 3.14 stdlib safe)."""
    if src_rate == dst_rate:
        return pcm_bytes
    if not pcm_bytes:
        return b""
    if src_rate <= 0 or dst_rate <= 0:
        raise AudioProtocolError("Sample rates must be positive integers.")
    if len(pcm_bytes) % SAMPLE_WIDTH_BYTES != 0:
        raise AudioProtocolError("PCM16 byte length must be even.")

    src_samples = array.array("h")
    src_samples.frombytes(pcm_bytes)
    n_src = len(src_samples)
    if n_src == 0:
        return b""
    if n_src == 1:
        n_dst = max(1, int(round(dst_rate / src_rate)))
        return array.array("h", [src_samples[0]] * n_dst).tobytes()

    n_dst = max(1, int(round(n_src * (dst_rate / src_rate))))
    ratio = (n_src - 1) / max(1, n_dst - 1)
    dst_samples = array.array("h")
    for idx in range(n_dst):
        pos = idx * ratio
        i0 = int(pos)
        i1 = min(i0 + 1, n_src - 1)
        frac = pos - i0
        val = int(round(src_samples[i0] * (1.0 - frac) + src_samples[i1] * frac))
        dst_samples.append(max(-32768, min(32767, val)))
    return dst_samples.tobytes()


def encode_b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode_b64(encoded: str) -> bytes:
    try:
        return base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise AudioProtocolError("Invalid base64 audio payload.", code="invalid_base64_audio") from exc
