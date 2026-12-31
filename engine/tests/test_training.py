"""Pausing and cancelling training. The full run is covered by scripts/try_live.py."""

import threading
import uuid

import psutil
import pytest

from studio.config import get_settings
from studio.voice.trainer import TrainingStopped, VoiceTrainer
from tests.samples import RATE, speech

settings = get_settings()
pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (settings.rvc_dir / "assets" / "pretrained_v2" / "f0D40k.pth").is_file(),
        reason="models missing",
    ),
]


def test_stopping_ends_every_process_and_discarding_leaves_no_recordings():
    trainer, name = VoiceTrainer(settings.rvc_dir, 1, 4), str(uuid.uuid4())
    folder, stop = settings.rvc_dir / "logs" / name, threading.Event()
    loads = []

    def clips():
        loads.append(1)
        threading.Timer(2.0, stop.set).start()
        return [(speech("hi_male"), RATE)]

    try:
        with pytest.raises(TrainingStopped):
            trainer.run(name, clips, stop, lambda _: None)
        assert loads and (folder / "source" / "0000.wav").is_file()
        assert [
            p for p in psutil.Process().children(recursive=True) if "train" in _command(p)
        ] == []
        with pytest.raises(TrainingStopped):  # a stop asked for earlier is honoured at once
            trainer.run(name, clips, stop, lambda _: None)
    finally:
        trainer.discard(name)
    assert not folder.exists()


def test_recordings_can_be_read_without_ffmpeg(tmp_path, monkeypatch):
    import shutil

    import numpy as np
    import soundfile as sf

    from studio.voice.rvc import add_to_path

    add_to_path(settings.rvc_dir)
    from infer.audio import _load_audio_ffmpeg

    sf.write(tmp_path / "clip.wav", speech("hi_male"), RATE)
    with_it = _load_audio_ffmpeg(str(tmp_path / "clip.wav"), 40_000)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    without = _load_audio_ffmpeg(str(tmp_path / "clip.wav"), 40_000)
    size = min(with_it.size, without.size)
    assert abs(with_it.size - without.size) < 100
    assert np.corrcoef(with_it[:size], without[:size])[0, 1] > 0.99


def _command(process: psutil.Process) -> str:
    try:
        return " ".join(process.cmdline())
    except psutil.Error:
        return ""
