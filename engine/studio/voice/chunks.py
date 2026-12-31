"""The audio frames exchanged with the page, and putting them in order.

Microphone frame:  sequence (uint32), capture time in ms (uint32), 16-bit mono samples
Converted frame:   sequence (uint32), capture time in ms (uint32), compute ms (float32),
                   flags (uint32), 16-bit mono samples
All little-endian. The capture time is the page's own clock, sent back so it can measure delay.
"""

import struct
import threading
from dataclasses import dataclass

import numpy as np

from studio.voice.speech import Samples

_IN = struct.Struct("<II")
_OUT = struct.Struct("<IIfI")
FLAG_AI_CONVERTED = 1
FLAG_SILENT = 2
MAX_FRAME_BYTES = 64 * 1024


class BadFrameError(ValueError):
    pass


@dataclass(frozen=True)
class MicFrame:
    sequence: int
    captured_ms: int
    audio: Samples


def read_frame(data: bytes) -> MicFrame:
    if not _IN.size < len(data) <= MAX_FRAME_BYTES or (len(data) - _IN.size) % 2:
        raise BadFrameError("Unexpected audio frame size")
    sequence, captured = _IN.unpack_from(data)
    audio = np.frombuffer(data, dtype="<i2", offset=_IN.size).astype(np.float32) / 32768
    return MicFrame(sequence, captured, audio)


def write_frame(
    sequence: int, captured_ms: int, compute_ms: float, silent: bool, audio: Samples
) -> bytes:
    flags = FLAG_AI_CONVERTED | (FLAG_SILENT if silent else 0)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    return _OUT.pack(sequence, captured_ms, compute_ms, flags) + pcm


class BlockBuffer:
    """Collects frames into fixed blocks. Short gaps become silence, late frames are dropped.

    Frames arrive on one thread and blocks are taken on another.
    """

    def __init__(self, block: int, max_waiting: int, max_gap: int = 25) -> None:
        self._block, self._max_waiting, self._max_gap = block, max_waiting, max_gap
        self._audio = np.zeros(0, dtype=np.float32)
        self._next: int | None = None
        self._captured_ms = 0
        self._rate_ms = 0.0
        self.dropped = 0
        self._lock = threading.Lock()

    @property
    def waiting(self) -> int:
        return self._audio.size

    def push(self, frame: MicFrame, sample_rate: int) -> None:
        with self._lock:
            self._push(frame, sample_rate)

    def _push(self, frame: MicFrame, sample_rate: int) -> None:
        if self._next is not None and frame.sequence < self._next:
            self.dropped += 1
            return
        parts = [self._audio]
        if self._next is not None and frame.sequence > self._next:
            missing = frame.sequence - self._next
            self.dropped += missing
            if missing <= self._max_gap:
                parts.append(np.zeros(missing * frame.audio.size, dtype=np.float32))
        self._next = frame.sequence + 1
        self._audio = np.concatenate([*parts, frame.audio])
        self._captured_ms, self._rate_ms = frame.captured_ms, sample_rate / 1000
        # When conversion falls behind, skip the oldest audio so the delay cannot keep growing.
        while self._audio.size > self._block + self._max_waiting:
            self._audio = self._audio[self._block :]
            self.dropped += max(1, self._block // max(frame.audio.size, 1))

    def pop(self) -> tuple[Samples, int] | None:
        """The next full block, and when its first sample was captured."""
        with self._lock:
            if self._audio.size < self._block:
                return None
            waiting_ms = self._audio.size / self._rate_ms
            block, self._audio = self._audio[: self._block], self._audio[self._block :]
            return block, max(0, round(self._captured_ms - waiting_ms))
