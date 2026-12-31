"""Pausing and cancelling training. The full run is covered by scripts/try_live.py."""

import sys
import threading
import time
import uuid

import psutil
import pytest

from studio.config import get_settings
from studio.voice.trainer import TrainingStopped, VoiceTrainer, _stop_tree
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


@pytest.mark.skipif(sys.platform == "win32", reason="process groups")
def test_stopping_also_ends_a_child_that_was_started_too_late_to_be_seen(monkeypatch):
    code = "import subprocess, time; subprocess.Popen(['sleep', '60']); time.sleep(60)"
    process = psutil.Popen([sys.executable, "-c", code], start_new_session=True)
    while not process.children():
        time.sleep(0.05)
    child = process.children()[0]
    monkeypatch.setattr(process, "children", lambda recursive: [])
    _stop_tree(process)
    psutil.wait_procs([child], timeout=5)
    assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE


def test_a_new_install_has_somewhere_to_save_the_voice(tmp_path, monkeypatch):
    """RVC ends without an error code when it cannot save, and the training is lost."""
    trainer, saved_to = VoiceTrainer(tmp_path, 1, 4), tmp_path / "assets" / "weights"
    found = []
    monkeypatch.setattr(trainer, "_run", lambda *_: found.append(saved_to.is_dir()))
    trainer._train("voice", tmp_path / "logs" / "voice", threading.Event(), lambda _: None)
    assert found == [True]


def _command(process: psutil.Process) -> str:
    try:
        return " ".join(process.cmdline())
    except psutil.Error:
        return ""
