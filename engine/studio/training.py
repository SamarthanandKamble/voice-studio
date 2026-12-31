"""Decides when to train, one voice at a time, out of the way of live use."""

import logging
import threading
import uuid

import numpy as np
from sqlalchemy import select

from studio.config import Settings
from studio.db import session_factory
from studio.live import LiveManager
from studio.meetings import MeetingManager
from studio.models import ProfileStatus, VoiceProfile
from studio.profiles import has_consent
from studio.storage import Storage
from studio.voice.speech import Samples, decode
from studio.voice.trainer import TrainingError, TrainingStopped, VoiceTrainer, on_mains_power

logger = logging.getLogger(__name__)
_CHECK_EVERY_S = 10.0


class TrainingManager:
    def __init__(
        self, settings: Settings, storage: Storage, live: LiveManager, meetings: MeetingManager
    ) -> None:
        self._settings, self._storage, self._live = settings, storage, live
        self._meetings = meetings
        self._trainer = VoiceTrainer(
            settings.rvc_dir, settings.train_epochs, settings.train_batch_size
        )
        self._wake, self._stop, self._quit = threading.Event(), threading.Event(), threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._current: uuid.UUID | None = None
        self._lock = threading.Lock()
        live.on_started = self._stop.set
        live.on_clips_saved = self._wake.set
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def shutdown(self) -> None:
        self._quit.set()
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=15)

    def wake(self) -> None:
        self._wake.set()

    def forget(self, profile_id: uuid.UUID) -> None:
        """Stop work on this voice and delete the training files."""
        with self._lock:
            running = self._current == profile_id
            if running:
                self._stop.set()
        if running:
            self._idle.wait(timeout=30)
        self._trainer.discard(str(profile_id))

    def waiting_for(self) -> str | None:
        """Why a voice with enough speech is not being trained right now."""
        if self._live.active or self._meetings.active:
            return "live_session"
        if not self._settings.train_on_battery and not on_mains_power():
            return "power"
        return None

    def _loop(self) -> None:
        while not self._quit.is_set():
            self._wake.wait(_CHECK_EVERY_S)
            self._wake.clear()
            if self._quit.is_set() or not self._settings.auto_train or self.waiting_for():
                continue
            try:
                if profile_id := self._next():
                    self._train(profile_id)
            except Exception:
                logger.exception("The training loop failed")

    def _next(self) -> uuid.UUID | None:
        with session_factory()() as db:
            return db.scalar(
                select(VoiceProfile.id)
                .where(
                    VoiceProfile.profile_status.in_(
                        [ProfileStatus.LEARNING, ProfileStatus.TRAINING]
                    ),
                    VoiceProfile.weights_path.is_(None),
                    VoiceProfile.speech_s >= self._settings.training_speech_s,
                )
                .order_by(VoiceProfile.updated_at)
                .limit(1)
            )

    def _train(self, profile_id: uuid.UUID) -> None:
        with self._lock:
            self._current = profile_id
            self._stop.clear()
            self._idle.clear()
        if (
            self._live.active or self._meetings.active
        ):  # a session may have started just before the flag was cleared
            self._stop.set()
        power = threading.Thread(target=self._watch_power, daemon=True)
        power.start()
        try:
            self._update(profile_id, profile_status=ProfileStatus.TRAINING, error=None)
            trained = self._trainer.run(
                str(profile_id),
                lambda: self._clips(profile_id),
                self._stop,
                lambda value: self._update(profile_id, train_progress=value),
            )
            self._finish(profile_id, trained.weights, trained.index)
        except TrainingStopped:
            logger.info("Training paused")
            self._update(profile_id, profile_status=ProfileStatus.LEARNING)
        except TrainingError as exc:
            self._update(profile_id, profile_status=ProfileStatus.FAILED, error=str(exc))
            self._trainer.discard(str(profile_id))
        finally:
            with self._lock:
                self._current = None
            self._idle.set()

    def _watch_power(self) -> None:
        while not self._idle.wait(5.0):
            if not self._settings.train_on_battery and not on_mains_power():
                self._stop.set()

    def _clips(self, profile_id: uuid.UUID) -> list[tuple[Samples, int]]:
        with session_factory()() as db:
            profile = db.get_one(VoiceProfile, profile_id)
            return [decode(self._storage.get(clip.path)) for clip in profile.clips]

    def _update(self, profile_id: uuid.UUID, **values: object) -> None:
        with session_factory()() as db:
            profile = db.get(VoiceProfile, profile_id)
            if profile is None or profile.profile_status == ProfileStatus.OFF:
                return
            for name, value in values.items():
                setattr(profile, name, value)
            db.commit()

    def _finish(self, profile_id: uuid.UUID, weights: bytes, index: bytes) -> None:
        speech = [_to_16k(audio, rate) for audio, rate in self._clips(profile_id)[:12]]
        voiced = self._live.runtime().voiced_pitch(np.concatenate(speech))
        with session_factory()() as db:
            profile = db.get(VoiceProfile, profile_id)
            if profile is None or not has_consent(db, profile.member_id):
                self._trainer.discard(str(profile_id))
                return
            weights_key, index_key = f"voices/{profile_id}.pth", f"voices/{profile_id}.index"
            self._storage.put(weights_key, weights)
            self._storage.put(index_key, index)
            profile.weights_path, profile.index_path = weights_key, index_key
            profile.pitch_hz = float(np.median(voiced)) if voiced.size else None
            profile.trained_speech_s = profile.speech_s
            profile.train_progress = 1.0
            profile.profile_status = ProfileStatus.READY
            # The voice no longer needs the recordings, so they are not kept.
            paths = [clip.path for clip in profile.clips]
            profile.clips.clear()
            member_id = profile.member_id
            db.commit()
        for path in paths:
            self._storage.delete(path)
        self._trainer.discard(str(profile_id))
        self._live.refresh_learning(member_id)


def _to_16k(audio: Samples, rate: int) -> Samples:
    import soxr

    return soxr.resample(audio, rate, 16_000)
