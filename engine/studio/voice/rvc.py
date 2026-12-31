"""Loads RVC voices and runs them on one block of audio at a time.

The network code comes from the RVC project (MIT), fetched into `vendor/rvc` by
`python -m scripts.setup`. This module replaces only its loader, which reads from fixed paths and
hides errors.
"""

import io
import logging
import sys
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import torch

logger = logging.getLogger(__name__)

_CONTENT_VERSION = "v2"


class EngineNotInstalledError(RuntimeError):
    pass


def add_to_path(rvc_dir: Path) -> None:
    if not (rvc_dir / "infer" / "rtrvc.py").is_file():
        raise EngineNotInstalledError(
            f"RVC is not installed in {rvc_dir}. Run: python -m scripts.setup"
        )
    if str(rvc_dir) not in sys.path:
        sys.path.insert(0, str(rvc_dir))


def pick_device(requested: str = "auto") -> str:
    if requested != "auto":
        return requested
    if torch.cuda.is_available():
        return "cuda:0"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


@dataclass(frozen=True)
class Voice:
    """A trained target voice, ready to use. Immutable, so sessions can share it."""

    key: str
    net: Any
    sample_rate: int
    index: Any | None
    index_vectors: np.ndarray | None
    median_pitch_hz: float


@dataclass
class _Precision:
    is_half: bool = False


class RvcRuntime:
    """Holds the shared networks. They are loaded once per process."""

    def __init__(self, rvc_dir: Path, device: str = "auto") -> None:
        add_to_path(rvc_dir)
        from infer.hubert import load_hubert_model
        from infer.pitch import PitchExtractor

        self.device = pick_device(device)
        self.lock = threading.Lock()
        """Held for each block: the networks and the GPU serve one block at a time."""
        self.content_model = load_hubert_model(self.device, False)
        self.pitch = PitchExtractor(self.device)
        logger.info("RVC runtime ready on %s", self.device)

    def load_voice(
        self, key: str, weights: bytes, index: bytes | None, median_pitch_hz: float
    ) -> Voice:
        from infer.module.commons import has_pitch_embedding
        from infer.module.models import SynthesizerTrnMs768NSFsid

        # weights_only stops a tampered voice file from running code.
        saved = torch.load(io.BytesIO(weights), map_location="cpu", weights_only=True)
        if saved.get("version") != _CONTENT_VERSION or not has_pitch_embedding(saved["weight"]):
            raise ValueError("Only RVC v2 voices with pitch are supported")
        config = list(saved["config"])
        config[-3] = saved["weight"]["emb_g.weight"].shape[0]
        net = SynthesizerTrnMs768NSFsid(*config, is_half=False)
        del net.enc_q
        net.load_state_dict(saved["weight"], strict=False)
        net = net.float().eval().to(self.device)
        net.remove_weight_norm()

        faiss_index, vectors = None, None
        if index:
            import faiss

            faiss_index = faiss.deserialize_index(np.frombuffer(index, dtype=np.uint8))
            # With one cluster searched, a small one yields too few matches and RVC skips the block.
            faiss.extract_index_ivf(faiss_index).nprobe = 4
            vectors = faiss_index.reconstruct_n(0, faiss_index.ntotal)
        return Voice(key, net, int(config[-1]), faiss_index, vectors, median_pitch_hz)

    def new_state(self, voice: Voice, index_rate: float) -> Any:
        """Per-session RVC state: the pitch history and settings, around the shared networks."""
        return _session_class()(self, voice, index_rate)

    def voiced_pitch(self, samples_16k: np.ndarray) -> np.ndarray:
        """Pitch in Hz of each voiced 10 ms frame. Unvoiced frames are left out."""
        import infer.pitch as pitch_module

        # RVC fills unvoiced frames by interpolation. Here only real voiced frames may count.
        original = pitch_module.interpolate_f0
        with self.lock:
            pitch_module.interpolate_f0 = lambda f0: f0
            try:
                hz = self.pitch(samples_16k.astype(np.float32))
            finally:
                pitch_module.interpolate_f0 = original
        return hz[hz > 0]


@lru_cache(maxsize=1)
def _session_class() -> type:
    from infer.rtrvc import RVC

    class SessionRvc(RVC):
        def __init__(self, runtime: RvcRuntime, voice: Voice, index_rate: float) -> None:
            self.config = _Precision()
            self.device = runtime.device
            self.f0_up_key = 0.0
            self.formant_shift = 0.0
            self.is_half = False
            self.index = voice.index
            self.big_npy = voice.index_vectors
            self.index_rate = index_rate if voice.index is not None else 0.0
            self.cache_pitch = torch.zeros(1024, device=self.device, dtype=torch.long)
            self.cache_pitchf = torch.zeros(1024, device=self.device, dtype=torch.float32)
            self.infer_count = 3  # past the first blocks, which upstream logs
            self.resample_kernel: dict[int, Any] = {}
            self.model = runtime.content_model
            self.net_g = voice.net
            self.tgt_sr = voice.sample_rate
            self.if_f0 = 1
            self.version = _CONTENT_VERSION
            self.pitch_extractor = runtime.pitch

    return SessionRvc
