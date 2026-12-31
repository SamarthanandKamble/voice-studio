"""Speech and a voice to test with."""

import io
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr
import torch

RATE = 48_000
CLIPS = Path(__file__).parent / "clips"


def speech(name: str) -> np.ndarray:
    audio, rate = sf.read(CLIPS / f"{name}.flac", dtype="float32")
    return soxr.resample(audio, rate, RATE)


def base_voice(rvc_dir: Path) -> bytes:
    """RVC's own pretrained speaker, packed as a voice file. A real voice, but nobody's here."""
    saved = torch.load(
        rvc_dir / "assets" / "pretrained_v2" / "f0G40k.pth", map_location="cpu", weights_only=True
    )
    weight = {k: v.half() for k, v in saved["model"].items() if "enc_q" not in k}
    resblocks = [[1, 3, 5], [1, 3, 5], [1, 3, 5]]
    config = [1025, 32, 192, 192, 768, 2, 6, 3, 0, "1", [3, 7, 11], resblocks,
              [10, 10, 2, 2], 512, [16, 16, 4, 4], 109, 256, 40_000]  # fmt: skip
    buffer = io.BytesIO()
    torch.save({"weight": weight, "config": config, "version": "v2", "f0": 1}, buffer)
    return buffer.getvalue()
