"""Collects a member's own speech from their microphone, without a recording step.

Audio reaches this module only while the member has agreed to learning and has not paused it. The
first stretch of speech sets what the member sounds like. After that, each stretch is compared
with it, and other people's speech is dropped without being saved.
"""

from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
import soxr

from studio.voice.speech import SAMPLE_RATE, Samples, SpeakerEmbedder, SpeechSegmenter


@dataclass(frozen=True)
class LearnerSettings:
    similarity_min: float = 0.5
    min_segment_s: float = 2.0
    """Shorter speech is too little to tell whose voice it is."""
    max_segment_s: float = 12.0
    anchor_s: float = 10.0
    """Speech used to set what the member sounds like."""
    min_level_dbfs: float = -40.0
    max_clipped_ratio: float = 0.001
    min_snr_db: float = 15.0


class Verdict(StrEnum):
    KEPT = "kept"
    TOO_SHORT = "too_short"
    TOO_QUIET = "too_quiet"
    DISTORTED = "distorted"
    NOISY = "noisy"
    ANOTHER_VOICE = "another_voice"
    INCONSISTENT = "inconsistent"
    """The first stretches do not match each other, so learning starts over."""


@dataclass(frozen=True)
class Clip:
    audio: Samples
    sample_rate: int
    speech: Samples
    """The same clip at 16 kHz."""

    @property
    def seconds(self) -> float:
        return self.audio.size / self.sample_rate


@dataclass
class Heard:
    verdict: Verdict
    seconds: float
    clips: list[Clip] = field(default_factory=list)
    """Clips to save. While the anchor is being set, they are held back until it is certain."""


def _dbfs(samples: Samples) -> float:
    return float(20 * np.log10(max(float(np.sqrt(np.mean(np.square(samples)))), 1e-7)))


class VoiceLearner:
    def __init__(
        self,
        segmenter: SpeechSegmenter,
        embedder: SpeakerEmbedder,
        sample_rate: int,
        settings: LearnerSettings,
        anchor: Samples | None = None,
    ) -> None:
        self._segmenter, self._embedder = segmenter, embedder
        self._settings, self._rate = settings, sample_rate
        self.anchor = anchor
        self._first: list[tuple[Clip, Samples]] = []
        self._to_16k = soxr.ResampleStream(sample_rate, SAMPLE_RATE, 1, dtype="float32")
        self._native = np.zeros(0, dtype=np.float32)
        self._native_start = 0
        self._keep = int(sample_rate * (settings.max_segment_s + 5))
        self._noise_db = -60.0

    def push(self, audio: Samples) -> list[Heard]:
        self._native = np.concatenate([self._native, audio])
        drop = self._native.size - self._keep
        if drop > 0:
            self._native, self._native_start = self._native[drop:], self._native_start + drop
        level = _dbfs(audio)
        # Follows the quietest level: drops at once, rises slowly.
        self._noise_db = min(level, self._noise_db + 0.02) if level > -90 else self._noise_db
        found = self._segmenter.push(self._to_16k.resample_chunk(audio))
        return [self._judge(start, speech) for start, speech in found]

    def finish(self) -> list[Heard]:
        return [self._judge(start, speech) for start, speech in self._segmenter.finish()]

    def _judge(self, start_16k: int, speech: Samples) -> Heard:
        limits, seconds = self._settings, speech.size / SAMPLE_RATE
        if seconds < limits.min_segment_s:
            return Heard(Verdict.TOO_SHORT, seconds)
        begin = max(0, round(start_16k * self._rate / SAMPLE_RATE) - self._native_start)
        audio = self._native[begin : begin + round(speech.size * self._rate / SAMPLE_RATE)].copy()
        level = _dbfs(speech)
        if level < limits.min_level_dbfs:
            return Heard(Verdict.TOO_QUIET, seconds)
        if np.mean(np.abs(audio) >= 0.999) > limits.max_clipped_ratio:
            return Heard(Verdict.DISTORTED, seconds)
        if level - self._noise_db < limits.min_snr_db:
            return Heard(Verdict.NOISY, seconds)

        clip, vector = Clip(audio, self._rate, speech), self._embedder.embed(speech)
        if self.anchor is not None:
            if float(self.anchor @ vector) < limits.similarity_min:
                return Heard(Verdict.ANOTHER_VOICE, seconds)
            return Heard(Verdict.KEPT, seconds, [clip])

        if any(float(vector @ other) < limits.similarity_min for _, other in self._first):
            self._first.clear()
            return Heard(Verdict.INCONSISTENT, seconds)
        self._first.append((clip, vector))
        if sum(c.seconds for c, _ in self._first) < limits.anchor_s:
            return Heard(Verdict.KEPT, seconds)
        mean = np.mean([v for _, v in self._first], axis=0)
        self.anchor = (mean / np.linalg.norm(mean)).astype(np.float32)
        clips = [c for c, _ in self._first]
        self._first.clear()
        return Heard(Verdict.KEPT, seconds, clips)
