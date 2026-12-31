"""Picks agreed friends' speech out of a meeting, where many people share one sound.

Only friends' own samples are known here. A stretch of speech is first split by who is speaking,
and moments when people talk over each other are cut out. Each person's part is then compared with
the friends. Whatever matches nobody, or two friends almost equally, is dropped and not kept in
any form: nothing is remembered about people who did not agree.
"""

import os
import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from multiprocessing import get_context, parent_process
from pathlib import Path
from typing import Protocol

import numpy as np
import sherpa_onnx
import soxr

from studio.voice.learner import Clip
from studio.voice.speech import SAMPLE_RATE, Samples, SpeakerEmbedder, SpeechSegmenter


@dataclass(frozen=True)
class MeetingSettings:
    similarity_min: float = 0.5
    margin_min: float = 0.1
    """How much better than the next friend the best match has to be."""
    min_speech_s: float = 2.5
    """Less speech than this by one person is too little to tell who it is."""
    min_piece_s: float = 1.0
    max_segment_s: float = 12.0
    edge_s: float = 0.1
    """Cut from both ends of a piece, where the next speaker may already be heard."""
    min_level_dbfs: float = -45.0
    window_s: float = 2.0
    window_similarity_min: float = 0.35
    """Every part of what is kept has to sound like the friend by itself. The limit is lower than
    for all of it together, because a short part says less about who is speaking."""


@dataclass
class MeetingHeard:
    friend: uuid.UUID | None
    """None: somebody who is not a friend, or speech that could not be told apart."""
    seconds: float
    clips: list[Clip] = field(default_factory=list)


Turns = dict[int, list[tuple[float, float]]]
"""For each person, the times in seconds when only they speak."""


class Splitter(Protocol):
    def alone(self, speech: Samples) -> Turns: ...


class SpeakerSplitter:
    """Tells where each person speaks alone within one stretch of speech."""

    def __init__(self, segmentation: Path, embedding: Path) -> None:
        self._diarization = sherpa_onnx.OfflineSpeakerDiarization(
            sherpa_onnx.OfflineSpeakerDiarizationConfig(
                segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                    pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                        model=str(segmentation)
                    ),
                ),
                embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding)),
                clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=0.5),
                min_duration_on=0.3,
                min_duration_off=0.1,
            )
        )

    def alone(self, speech: Samples) -> Turns:
        turns = self._diarization.process(speech).sort_by_start_time()
        found: Turns = {}
        for turn in turns:
            pieces = [(turn.start, turn.end)]
            for other in turns:
                if other.speaker != turn.speaker:
                    pieces = [p for piece in pieces for p in _without(piece, other)]
            found.setdefault(turn.speaker, []).extend(pieces)
        return found


_splitter: SpeakerSplitter | None = None


def _load(segmentation: Path, embedding: Path) -> None:
    global _splitter
    threading.Thread(target=_leave_with_parent, daemon=True).start()
    _splitter = SpeakerSplitter(segmentation, embedding)


def _leave_with_parent() -> None:
    """Without this, the process would stay behind if the engine is killed."""
    if parent := parent_process():
        parent.join()
        os._exit(0)


def _alone(speech: Samples) -> Turns:
    assert _splitter is not None
    return _splitter.alone(speech)


class SplitterProcess:
    """The splitter in a process of its own. It holds Python's lock for most of a second, which
    would stall a voice being converted at the same time."""

    def __init__(self, segmentation: Path, embedding: Path) -> None:
        self._pool = ProcessPoolExecutor(1, get_context("spawn"), _load, (segmentation, embedding))

    def alone(self, speech: Samples) -> Turns:
        return self._pool.submit(_alone, speech).result(timeout=60)

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def _without(piece: tuple[float, float], other: object) -> list[tuple[float, float]]:
    start, end = piece
    other_start, other_end = other.start, other.end  # type: ignore[attr-defined]
    if other_end <= start or other_start >= end:
        return [piece]
    return [p for p in ((start, other_start), (other_end, end)) if p[1] > p[0]]


class MeetingListener:
    def __init__(
        self,
        segmenter: SpeechSegmenter,
        splitter: Splitter,
        embedder: SpeakerEmbedder,
        sample_rate: int,
        settings: MeetingSettings,
    ) -> None:
        self._segmenter, self._splitter, self._embedder = segmenter, splitter, embedder
        self._rate, self._settings = sample_rate, settings
        self._to_16k = soxr.ResampleStream(sample_rate, SAMPLE_RATE, 1, dtype="float32")
        self._native = np.zeros(0, dtype=np.float32)
        self._native_start = 0
        self._keep = int(sample_rate * (settings.max_segment_s + 5))
        self.friends: Mapping[uuid.UUID, Samples] = {}
        """What each agreed friend sounds like. May change at any time during the meeting."""

    def push(self, audio: Samples) -> list[MeetingHeard]:
        self._native = np.concatenate([self._native, audio])
        drop = self._native.size - self._keep
        if drop > 0:
            self._native, self._native_start = self._native[drop:], self._native_start + drop
        found = self._segmenter.push(self._to_16k.resample_chunk(audio))
        return [heard for start, speech in found for heard in self._judge(start, speech)]

    def _judge(self, start: int, speech: Samples) -> list[MeetingHeard]:
        limits = self._settings
        if speech.size < limits.min_speech_s * SAMPLE_RATE:
            return [MeetingHeard(None, speech.size / SAMPLE_RATE)]
        heard = []
        for pieces in self._splitter.alone(speech).values():
            inside = [(a + limits.edge_s, b - limits.edge_s) for a, b in pieces]
            inside = [(a, b) for a, b in inside if b - a >= limits.min_piece_s]
            seconds = sum(b - a for a, b in inside)
            if not inside:
                continue
            clips = [self._cut(start, speech, a, b) for a, b in inside]
            friend = None
            if seconds >= limits.min_speech_s:
                friend = self._whose(np.concatenate([c.speech for c in clips]))
            if friend is not None:
                clips = [c for c in clips if self._all_of(c.speech, friend)]
                kept = sum(c.seconds for c in clips)
                heard.append(MeetingHeard(friend, kept, clips))
                seconds -= kept
            if seconds > 0.05:
                heard.append(MeetingHeard(None, seconds))
        return heard

    def _whose(self, speech: Samples) -> uuid.UUID | None:
        limits, friends = self._settings, self.friends
        level = 20 * np.log10(max(float(np.sqrt(np.mean(np.square(speech)))), 1e-7))
        if not friends or level < limits.min_level_dbfs:
            return None
        vector = self._embedder.embed(speech)
        scores = sorted(((float(a @ vector), f) for f, a in friends.items()), reverse=True)
        best, friend = scores[0]
        second = scores[1][0] if len(scores) > 1 else -1.0
        if best < limits.similarity_min or best - second < limits.margin_min:
            return None
        return friend

    def _all_of(self, speech: Samples, friend: uuid.UUID) -> bool:
        """Catches another person's words inside the friend's, missed when they were split."""
        size = int(self._settings.window_s * SAMPLE_RATE)
        starts = [*range(0, max(1, speech.size - size), size // 2), max(0, speech.size - size)]
        for start in dict.fromkeys(starts):
            vector = self._embedder.embed(speech[start : start + size])
            scores = {f: float(a @ vector) for f, a in self.friends.items()}
            if scores[friend] < max(self._settings.window_similarity_min, *scores.values()):
                return False
        return True

    def _cut(self, start: int, speech: Samples, a: float, b: float) -> Clip:
        begin = round((start / SAMPLE_RATE + a) * self._rate) - self._native_start
        audio = self._native[max(0, begin) : begin + round((b - a) * self._rate)].copy()
        return Clip(audio, self._rate, speech[int(a * SAMPLE_RATE) : int(b * SAMPLE_RATE)].copy())
