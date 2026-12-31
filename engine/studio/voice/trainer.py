"""Trains an RVC voice from a member's clips, in separate processes that can be stopped.

Stopping is safe at any point: training continues from its last checkpoint next time.
"""

import logging
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import psutil
import soundfile as sf

from studio.voice.speech import Samples

logger = logging.getLogger(__name__)

_EPOCH = re.compile(r"====> Epoch: (\d+)")
_CHECKPOINT_EVERY = 5


class TrainingStopped(Exception):
    """Stopped on request. The work folder is kept, so a later run continues."""


class TrainingError(Exception):
    pass


@dataclass(frozen=True)
class TrainedVoice:
    weights: bytes
    index: bytes


class VoiceTrainer:
    def __init__(self, rvc_dir: Path, epochs: int, batch_size: int) -> None:
        self._rvc = rvc_dir.resolve()
        self._epochs, self._batch_size = epochs, batch_size

    def _folder(self, name: str) -> Path:
        return self._rvc / "logs" / name

    def discard(self, name: str) -> None:
        """Delete everything a run left behind, including unencrypted copies of the clips."""
        folder = self._folder(name)
        for _ in range(5):  # another program may be looking at a file just now
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
            time.sleep(0.2)
        else:
            logger.error("Could not delete the training files in %s", folder)
        for path in (self._rvc / "assets" / "weights").glob(f"{name}*.pth"):
            path.unlink(missing_ok=True)

    def run(
        self,
        name: str,
        load_clips: Callable[[], list[tuple[Samples, int]]],
        stop: threading.Event,
        progress: Callable[[float], None],
    ) -> TrainedVoice:
        folder = self._folder(name)
        prepared = folder / "filelist.txt"
        if not prepared.is_file():
            self.discard(name)
            self._prepare(name, folder, load_clips(), stop)
        self._train(name, folder, stop, progress)

        self._run(["train.train_index", "--experiment", name, "--version", "v2",
                   "--output", str(folder / "index"), "--workers", "2",
                   "--mode", "single"], stop)  # fmt: skip
        indexes = list(folder.glob("added_*.index"))
        weights = self._rvc / "assets" / "weights" / f"{name}.pth"
        if not indexes or not weights.is_file():
            raise TrainingError("Training finished without producing a voice")
        return TrainedVoice(weights.read_bytes(), indexes[0].read_bytes())

    def _prepare(
        self, name: str, folder: Path, clips: list[tuple[Samples, int]], stop: threading.Event
    ) -> None:
        source = folder / "source"
        source.mkdir(parents=True, mode=0o700)
        folder.chmod(0o700)
        for number, (audio, rate) in enumerate(clips):
            sf.write(source / f"{number:04}.wav", audio, rate, subtype="PCM_16")
        self._run(["train.preprocess", "--input", str(source), "--sr", "40000",
                   "--workers", "2", "--exp-dir", str(folder)], stop)  # fmt: skip
        self._run(["train.dataset.extract_f0", "--exp-dir", str(folder)], stop)
        self._run(["train.dataset.extract_hubert_feature", "--device", _feature_device(),
                   "--version", "v2", "--exp-dir", str(folder)], stop)  # fmt: skip

        rows = []
        for wav in sorted((folder / "0_gt_wavs").glob("*.wav")):
            parts = (
                wav,
                folder / "3_feature768" / f"{wav.stem}.npy",
                folder / "2a_f0" / f"{wav.name}.npy",
                folder / "2b-f0nsf" / f"{wav.name}.npy",
            )
            if all(part.is_file() for part in parts):
                rows.append("|".join([*(part.as_posix() for part in parts), "0"]))
        if not rows:
            raise TrainingError("No usable speech was found in the recordings")
        mute = (self._rvc / "logs" / "mute").as_posix()
        silence = (
            f"{mute}/0_gt_wavs/mute40k.wav|{mute}/3_feature768/mute.npy|"
            f"{mute}/2a_f0/mute.wav.npy|{mute}/2b-f0nsf/mute.wav.npy|0"
        )
        rows += [silence, silence]
        random.Random(0).shuffle(rows)
        shutil.copy(self._rvc / "configs" / "v1" / "40k.json", folder / "config.json")
        # Written last: its presence means the preparation is complete.
        partial = folder / "filelist.partial"
        partial.write_text("\n".join(rows), encoding="utf-8")
        partial.replace(folder / "filelist.txt")

    def _train(
        self, name: str, folder: Path, stop: threading.Event, progress: Callable[[float], None]
    ) -> None:
        pretrained = self._rvc / "assets" / "pretrained_v2"
        log = folder / "train.log"
        # RVC saves the finished voice here, and only prints an error when the folder is missing.
        (self._rvc / "assets" / "weights").mkdir(parents=True, exist_ok=True)

        def report() -> None:
            if log.is_file():
                done = _EPOCH.findall(log.read_text(encoding="utf-8", errors="replace"))
                if done:
                    progress(min(int(done[-1]) / self._epochs, 1.0))

        self._run(["train.train", "-e", name, "-sr", "40k", "-bs", str(self._batch_size),
                   "-g", "0", "-te", str(self._epochs), "-se", str(_CHECKPOINT_EVERY),
                   "-pg", str(pretrained / "f0G40k.pth"), "-pd", str(pretrained / "f0D40k.pth"),
                   "-l", "1", "-c", "1", "-sw", "0", "-v", "v2"], stop, report)  # fmt: skip

    def _run(
        self, module: list[str], stop: threading.Event, tick: Callable[[], None] | None = None
    ) -> None:
        if stop.is_set():
            raise TrainingStopped
        env = os.environ | {"PYTORCH_ENABLE_MPS_FALLBACK": "1", "LANG": "en_US.UTF-8"}
        with (self._rvc / "logs" / "last-run.log").open("w", encoding="utf-8") as output:
            process = psutil.Popen(
                [sys.executable, "-m", *module],
                cwd=self._rvc, env=env, stdout=output, stderr=subprocess.STDOUT,
                start_new_session=True,  # so that all its children can be stopped together
            )  # fmt: skip
            _lower_priority(process)
            try:
                while True:
                    if tick:
                        tick()
                    if stop.wait(1.0):
                        raise TrainingStopped
                    if process.poll() is not None:
                        break
            finally:
                _stop_tree(process)
        if process.returncode != 0:
            tail = Path(output.name).read_text(encoding="utf-8", errors="replace")[-1500:]
            logger.error("%s failed:\n%s", module[0], tail)
            raise TrainingError(f"Training stopped with an error in {module[0]}")
        if tick:
            tick()


def _feature_device() -> str:
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def _lower_priority(process: psutil.Popen) -> None:
    try:
        process.nice(getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", 10))
    except psutil.Error:
        logger.debug("Could not lower the training priority")


def _stop_tree(process: psutil.Popen) -> None:
    """Data loading runs in child processes, which must not outlive the trainer."""
    try:
        family = [*process.children(recursive=True), process]
    except psutil.NoSuchProcess:
        family = []
    for member in family:
        try:
            member.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(family, timeout=5)
    for member in alive:
        try:
            member.kill()
        except psutil.NoSuchProcess:
            pass
    if sys.platform != "win32":
        # A child started while the list was being made is not in it, but is in this group.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):  # nobody left
            pass


def on_mains_power() -> bool:
    """True on desktop computers too, which report no battery."""
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    return battery is None or bool(battery.power_plugged)
