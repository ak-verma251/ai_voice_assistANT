"""Bounded per-turn audio chunk queueing and temporary fallback buffering."""

from __future__ import annotations

import asyncio
from typing import Iterator, Optional


class AudioChunkManager:
    """Manages incremental uplink audio chunks without retaining conversation-wide raw audio."""

    def __init__(
        self,
        *,
        max_queue_size: int = 128,
        max_turn_bytes: int = 1_920_000,
    ) -> None:
        self._queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue(maxsize=max_queue_size)
        self._max_turn_bytes = max_turn_bytes
        self._turn_buffer = bytearray()

    @property
    def buffered_bytes(self) -> int:
        return len(self._turn_buffer)

    def append_chunk(self, pcm_bytes: bytes) -> None:
        """Queue incremental chunk for streaming STT and record bounded current-turn fallback."""
        if not pcm_bytes:
            return

        if len(self._turn_buffer) + len(pcm_bytes) <= self._max_turn_bytes:
            self._turn_buffer.extend(pcm_bytes)

        if self._queue.full():
            # Drop oldest queued frame under extreme backpressure instead of blocking WS reader
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self._queue.put_nowait(pcm_bytes)

    async def get_next_chunk(self, timeout_sec: float = 0.25) -> Optional[bytes]:
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            return None

    def get_turn_pcm_and_clear(self) -> bytes:
        """Return buffered PCM for current turn (e.g. REST fallback) and wipe immediately."""
        data = bytes(self._turn_buffer)
        self._zero_and_clear_turn_buffer()
        return data

    def _zero_and_clear_turn_buffer(self) -> None:
        if self._turn_buffer:
            self._turn_buffer[:] = bytes(len(self._turn_buffer))
            self._turn_buffer.clear()

    def clear_turn(self) -> None:
        """Purge current-turn audio buffer (zero-filled) and pending queued chunks."""
        self._zero_and_clear_turn_buffer()
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    @staticmethod
    def slice_chunks(pcm_bytes: bytes, chunk_size: int) -> Iterator[bytes]:
        for offset in range(0, len(pcm_bytes), chunk_size):
            yield pcm_bytes[offset : offset + chunk_size]
