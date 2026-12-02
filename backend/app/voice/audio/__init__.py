"""Real-time audio capture protocol, chunking, encoding/decoding, VAD, and streaming manager."""

from .audio_capture_protocol import (
    BINARY_FRAME_MAGIC,
    BINARY_HEADER_FORMAT,
    BINARY_HEADER_SIZE,
    DEFAULT_CHUNK_DURATION_MS,
    DEFAULT_SAMPLE_RATE,
    MAX_FRAME_BYTES,
    PROTOCOL_VERSION,
    AudioCaptureSpec,
    AudioCodecId,
    AudioProtocolError,
    validate_pcm_s16le_bytes,
)
from .audio_chunk_manager import AudioChunkManager
from .audio_decoder import AudioDecoder, DecodedAudioFrame
from .audio_encoder import (
    decode_b64,
    encode_b64,
    encode_hlva_frame,
    pcm16_to_wav_bytes,
    resample_pcm16_linear,
    wav_bytes_to_pcm16,
)
from .audio_stream_manager import AudioStreamManager, VoiceSessionHandler
from .vad_manager import VADDecision, VADManager, compute_pcm16_rms

__all__ = [
    "AudioCaptureSpec",
    "AudioChunkManager",
    "AudioCodecId",
    "AudioDecoder",
    "AudioProtocolError",
    "AudioStreamManager",
    "BINARY_FRAME_MAGIC",
    "BINARY_HEADER_FORMAT",
    "BINARY_HEADER_SIZE",
    "DEFAULT_CHUNK_DURATION_MS",
    "DEFAULT_SAMPLE_RATE",
    "DecodedAudioFrame",
    "MAX_FRAME_BYTES",
    "PROTOCOL_VERSION",
    "VADDecision",
    "VADManager",
    "VoiceSessionHandler",
    "compute_pcm16_rms",
    "decode_b64",
    "encode_b64",
    "encode_hlva_frame",
    "pcm16_to_wav_bytes",
    "resample_pcm16_linear",
    "validate_pcm_s16le_bytes",
    "wav_bytes_to_pcm16",
]
