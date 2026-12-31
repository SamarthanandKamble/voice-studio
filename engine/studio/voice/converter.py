"""Turns a stream of microphone audio into a stream of converted audio.

The block pipeline (context window, crossfade, best-overlap search) follows RVC's own real-time
app (MIT). Each session has its own converter, so audio from two people never mixes.
"""

import math
import time
from dataclasses import dataclass

import numpy as np
import torch
import torch.nn.functional as F
from numpy.typing import NDArray
from torchaudio.transforms import Resample

from studio.voice.rvc import RvcRuntime, Voice

Samples = NDArray[np.float32]


@dataclass(frozen=True)
class LiveSettings:
    block_ms: int = 160
    crossfade_ms: int = 50
    context_ms: int = 2500
    index_rate: float = 0.5
    gate_dbfs: float = -55.0
    """Quieter than this is treated as silence, so background noise is not turned into speech."""
    gate_hold_ms: int = 400
    pitch_first_s: float = 0.8
    """Voiced speech needed before a new speaker is converted at all."""
    pitch_settled_s: float = 8.0
    """Voiced speech after which the speaker's pitch is final."""
    max_shift: float = 24.0


@dataclass(frozen=True)
class BlockResult:
    audio: Samples
    compute_ms: float
    silent: bool


class StreamConverter:
    def __init__(
        self,
        runtime: RvcRuntime,
        voice: Voice,
        sample_rate: int,
        settings: LiveSettings,
        source_pitch_hz: float | None = None,
    ) -> None:
        if sample_rate % 100 or not 16_000 <= sample_rate <= 96_000:
            raise ValueError("Unsupported sample rate")
        self._runtime = runtime
        self._settings = settings
        self.sample_rate = sample_rate
        self.source_pitch_hz = source_pitch_hz
        self.pitch_settled = source_pitch_hz is not None
        self._probe: list[Samples] = []
        self._voiced: list[Samples] = []
        self._quiet_ms = 1e9

        self._hop = hop = sample_rate // 100  # 10 ms, the step RVC works in
        self.block = max(2, round(settings.block_ms / 10)) * hop
        self._block_16k = self.block // hop * 160
        self._fade = min(round(settings.crossfade_ms / 10), 4) * hop
        extra = round(settings.context_ms / 10) * hop
        held_back = round(settings.crossfade_ms / 10) * hop + hop
        self.held_back_ms = 1000 * held_back / sample_rate
        """Each block's sound starts this much before the block: it is kept for the crossfade."""
        total = extra + held_back + self.block
        self._skip_head = extra // hop
        self._return_length = (self.block + self._fade + hop) // hop

        device = runtime.device
        self._input = torch.zeros(total, device=device)
        self._input_16k = torch.zeros(total // hop * 160, device=device)
        self._tail = torch.zeros(self._fade, device=device)
        self._kernel = torch.ones(1, 1, self._fade, device=device)
        ramp = torch.linspace(0.0, 1.0, self._fade, device=device)
        self._fade_in = torch.sin(0.5 * math.pi * ramp) ** 2
        self._to_16k = Resample(sample_rate, 16_000).to(device)
        self.voice: Voice
        self.set_voice(voice)

    def set_voice(self, voice: Voice) -> None:
        """Switch the target. The next block fades from the old voice into the new one."""
        self.voice = voice
        self._rvc = self._runtime.new_state(voice, self._settings.index_rate)
        self._from_model = (
            Resample(voice.sample_rate, self.sample_rate).to(self._runtime.device)
            if voice.sample_rate != self.sample_rate
            else None
        )
        self._update_shift()

    @property
    def shift(self) -> float:
        return float(self._rvc.f0_up_key)

    def _update_shift(self) -> None:
        shift = 0.0
        if self.source_pitch_hz and self.voice.median_pitch_hz:
            shift = 12 * math.log2(self.voice.median_pitch_hz / self.source_pitch_hz)
        limit = self._settings.max_shift
        self._rvc.change_key(max(-limit, min(limit, shift)))

    def _learn_pitch(self, block_16k: Samples) -> None:
        """Find the speaker's usual pitch, refining it over their first seconds of speech.

        Once it settles it stays fixed, so only their intonation moves the output.
        """
        self._probe.append(block_16k)
        if sum(p.size for p in self._probe) < 16_000 * 0.6:
            return
        self._voiced.append(self._runtime.voiced_pitch(np.concatenate(self._probe)))
        self._probe.clear()
        voiced = np.concatenate(self._voiced)
        seconds = voiced.size / 100
        if seconds >= self._settings.pitch_first_s:
            self.source_pitch_hz = float(np.median(voiced))
            self._update_shift()
        self.pitch_settled = seconds >= self._settings.pitch_settled_s

    def warm_up(self) -> None:
        """Run once before real audio, because the first block compiles kernels."""
        known = (self.source_pitch_hz, self.pitch_settled)
        self.source_pitch_hz, self.pitch_settled = 150.0, True
        t = np.arange(self.block, dtype=np.float32) / self.sample_rate
        for _ in range(2):
            self.process((0.05 * np.sin(2 * np.pi * 150 * t)).astype(np.float32))
        self.source_pitch_hz, self.pitch_settled = known
        self._quiet_ms = 1e9
        for buffer in (self._input, self._input_16k, self._tail):
            buffer.zero_()
        self._rvc.cache_pitch.zero_()
        self._rvc.cache_pitchf.zero_()

    @torch.no_grad()
    def process(self, audio: Samples) -> BlockResult:
        """Convert exactly one block. The result has the same length."""
        if audio.shape != (self.block,):
            raise ValueError(f"Expected {self.block} samples, got {audio.shape}")
        started = time.perf_counter()

        level = 20 * math.log10(max(float(np.sqrt(np.mean(np.square(audio)))), 1e-7))
        block_ms = 1000 * self.block / self.sample_rate
        self._quiet_ms = 0.0 if level > self._settings.gate_dbfs else self._quiet_ms + block_ms
        gated = self._quiet_ms > self._settings.gate_hold_ms

        with self._runtime.lock:
            block_16k = self._append(audio)
        if not gated and not self.pitch_settled:
            self._learn_pitch(block_16k)
        if gated or self.source_pitch_hz is None:
            # Finish the sound already in progress, then stay silent.
            out = np.zeros(self.block, dtype=np.float32)
            out[: self._fade] = (self._tail * (1 - self._fade_in)).cpu().numpy()
            self._tail.zero_()
            return BlockResult(out, 1000 * (time.perf_counter() - started), True)

        with self._runtime.lock:
            raw = self._rvc.infer(
                self._input_16k, self._block_16k, self._skip_head, self._return_length
            )
            if self._from_model is not None:
                raw = self._from_model(raw)
            out = self._join(raw).cpu().numpy()
        out = np.clip(np.nan_to_num(out), -1.0, 1.0).astype(np.float32)
        return BlockResult(out, 1000 * (time.perf_counter() - started), False)

    def _append(self, audio: Samples) -> Samples:
        self._input = torch.roll(self._input, -self.block)
        self._input[-self.block :] = torch.from_numpy(audio).to(self._input.device)
        self._input_16k = torch.roll(self._input_16k, -self._block_16k)
        # Resample with 20 ms of earlier audio, then drop the first 10 ms, to hide the edge.
        fresh = self._to_16k(self._input[-self.block - 2 * self._hop :])[160:]
        self._input_16k[-fresh.shape[0] :] = fresh
        return self._input_16k[-self._block_16k :].cpu().numpy()

    def _join(self, raw: torch.Tensor) -> torch.Tensor:
        """Line the new audio up with the previous tail where they match best, then crossfade."""
        window = raw[None, None, : self._fade + self._hop]
        match = F.conv1d(window, self._tail[None, None, :])
        energy = torch.sqrt(F.conv1d(window**2, self._kernel) + 1e-8)
        offset = int(torch.argmax((match / energy)[0, 0]).item())
        raw = raw[offset:].clone()
        raw[: self._fade] = raw[: self._fade] * self._fade_in + self._tail * (1 - self._fade_in)
        self._tail = raw[self.block : self.block + self._fade].clone()
        return raw[: self.block]
