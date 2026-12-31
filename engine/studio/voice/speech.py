"""Finds speech and compares voices. Everything here works on 16 kHz mono float32."""

import io
from pathlib import Path

import numpy as np
import sherpa_onnx
import soundfile as sf
from numpy.typing import NDArray

Samples = NDArray[np.float32]
SAMPLE_RATE = 16_000
_FRAME = 512  # fixed by the Silero model


class SpeechSegmenter:
    """Cuts a live stream into stretches of speech."""

    def __init__(self, model: Path, max_s: float) -> None:
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(model)
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.min_silence_duration = 0.5
        config.silero_vad.max_speech_duration = max_s
        config.sample_rate = SAMPLE_RATE
        self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=max_s * 3)
        self._pending = np.zeros(0, dtype=np.float32)

    def push(self, samples: Samples) -> list[tuple[int, Samples]]:
        """Return each finished stretch of speech and the sample it starts at."""
        data = np.concatenate([self._pending, samples])
        usable = data.size - data.size % _FRAME
        self._pending = data[usable:]
        for offset in range(0, usable, _FRAME):
            self._vad.accept_waveform(data[offset : offset + _FRAME])
        return self._drain()

    def finish(self) -> list[tuple[int, Samples]]:
        self._vad.flush()
        return self._drain()

    def _drain(self) -> list[tuple[int, Samples]]:
        segments = []
        while not self._vad.empty():
            segment = self._vad.front
            segments.append((segment.start, np.asarray(segment.samples, dtype=np.float32)))
            self._vad.pop()
        return segments


class SpeakerEmbedder:
    def __init__(self, model: Path) -> None:
        self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=1)
        )

    def embed(self, speech: Samples) -> Samples:
        stream = self._extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, speech)
        stream.input_finished()
        vector = np.asarray(self._extractor.compute(stream), dtype=np.float32)
        return vector / max(float(np.linalg.norm(vector)), 1e-9)


def encode(samples: Samples, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    sf.write(buffer, np.clip(samples, -1, 1), sample_rate, format="FLAC", subtype="PCM_16")
    return buffer.getvalue()


def decode(data: bytes) -> tuple[Samples, int]:
    samples, rate = sf.read(io.BytesIO(data), dtype="float32")
    return samples, rate
