"""Live sessions: one microphone in, one converted voice out, learning on the side."""

import logging
import queue
import threading
import time
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import select, update

from studio.config import Settings
from studio.db import session_factory
from studio.models import ConversionMetric, ConversionSession, Member, VoiceProfile, now
from studio.profiles import NotAllowedError, has_consent, save_clips, usable_profile
from studio.storage import Storage
from studio.voice.chunks import BlockBuffer, MicFrame, write_frame
from studio.voice.converter import StreamConverter
from studio.voice.learner import Heard, Verdict, VoiceLearner
from studio.voice.rvc import RvcRuntime, Voice
from studio.voice.speech import SpeakerEmbedder, SpeechSegmenter

logger = logging.getLogger(__name__)

Send = Callable[[bytes | dict[str, Any]], None]
_METRICS_EVERY_S = 2.0
_CACHED_VOICES = 3


class BusyError(Exception):
    pass


@dataclass(eq=False)
class LiveSession:
    member_id: uuid.UUID
    sample_rate: int
    send: Send | None
    guest: bool = False
    """A friend on a private link: teaches their voice, and can never convert."""
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    profile_id: uuid.UUID | None = None
    record_id: uuid.UUID | None = None
    detached_at: float | None = None
    page_latency_ms: float | None = None
    learner: VoiceLearner | None = None
    converter: StreamConverter | None = None
    buffer: BlockBuffer | None = None
    out_sequence: int = 0
    compute_ms: deque[float] = field(default_factory=lambda: deque(maxlen=100))
    metrics_sent: float = 0.0
    closed: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)
    """Guards the converter and buffer, which are replaced when the voice is switched."""
    wake: threading.Event = field(default_factory=threading.Event)
    heard: queue.Queue[np.ndarray | None] = field(default_factory=lambda: queue.Queue(maxsize=1500))

    def emit(self, message: bytes | dict[str, Any]) -> None:
        if self.send is not None:
            self.send(message)


class LiveManager:
    def __init__(self, settings: Settings, storage: Storage) -> None:
        self._settings, self._storage = settings, storage
        self._runtime: RvcRuntime | None = None
        self._runtime_lock = threading.Lock()
        self._voices: OrderedDict[uuid.UUID, Voice] = OrderedDict()
        self._sessions: dict[uuid.UUID, LiveSession] = {}
        self._lock = threading.Lock()
        self._embedder: SpeakerEmbedder | None = None
        self.on_started: Callable[[], None] = lambda: None
        self.on_clips_saved: Callable[[], None] = lambda: None
        self.on_learning_changed: Callable[[], None] = lambda: None

    # -- models ---------------------------------------------------------------------------------

    def runtime(self) -> RvcRuntime:
        with self._runtime_lock:
            if self._runtime is None:
                self._runtime = RvcRuntime(self._settings.rvc_dir, self._settings.device)
            return self._runtime

    def _voice(self, profile: VoiceProfile) -> Voice:
        with self._lock:
            if voice := self._voices.get(profile.id):
                self._voices.move_to_end(profile.id)
                return voice
        assert profile.weights_path
        voice = self.runtime().load_voice(
            str(profile.id),
            self._storage.get(profile.weights_path),
            self._storage.get(profile.index_path) if profile.index_path else None,
            profile.pitch_hz or 0.0,
        )
        with self._lock:
            self._voices[profile.id] = voice
            while len(self._voices) > _CACHED_VOICES:
                self._voices.popitem(last=False)
        return voice

    # -- sessions -------------------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return bool(self._sessions)

    def open(
        self, member_id: uuid.UUID, sample_rate: int, send: Send, guest: bool = False
    ) -> LiveSession:
        """The microphone is on. Conversion starts only once a voice is chosen."""
        self._drop_expired()
        session = LiveSession(member_id, sample_rate, None, guest)
        limit = self._settings.max_guests_live if guest else self._settings.max_live_sessions
        with self._lock:
            alike = [s for s in self._sessions.values() if s.guest == guest]
            if guest and any(s.member_id == member_id for s in alike):
                raise BusyError("This link is already open with the microphone on.")
            if len(alike) >= limit:
                raise BusyError("Another live session is already running on this computer.")
            self._sessions[session.id] = session
        self.on_started()
        self.refresh_learning(member_id)
        session.send = send  # from here on, so that `ready` is the first thing the page hears
        for work in (self._convert_loop, self._learn_loop):
            threading.Thread(target=work, args=(session,), daemon=True).start()
        return session

    def resume(self, session_id: uuid.UUID, member_id: uuid.UUID, send: Send) -> LiveSession | None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.member_id != member_id or session.closed:
                return None
            session.send, session.detached_at = send, None
            return session

    def detach(self, session: LiveSession, send: Send) -> None:
        """The connection dropped. Keep the session for a moment so the page can return to it."""
        with self._lock:
            if session.send is send:  # not already taken over by a newer connection
                session.send, session.detached_at = None, time.monotonic()
        timer = threading.Timer(self._settings.resume_seconds + 0.5, self._drop_expired)
        timer.daemon = True
        timer.start()

    def _drop_expired(self) -> None:
        limit = time.monotonic() - self._settings.resume_seconds
        for session in list(self._sessions.values()):
            if session.detached_at is not None and session.detached_at <= limit:
                self.close(session)

    def close(self, session: LiveSession) -> None:
        with self._lock:
            if self._sessions.pop(session.id, None) is None:
                return
        session.closed = True
        session.wake.set()
        session.heard.put(None)
        self._stop_converting(session)

    def close_for(self, member_id: uuid.UUID) -> None:
        for session in list(self._sessions.values()):
            if session.member_id == member_id:
                self.close(session)

    def close_all(self) -> None:
        for session in list(self._sessions.values()):
            self.close(session)

    def push(self, session: LiveSession, frame: MicFrame) -> None:
        # Never wait for session.lock here: it is held while a block converts, and waiting would
        # leave audio piling up in the connection, where it adds delay that nothing can skip.
        if (buffer := session.buffer) is not None:
            buffer.push(frame, session.sample_rate)
        if session.learner is not None:
            try:
                session.heard.put_nowait(frame.audio)
            except queue.Full:
                logger.warning("Learning fell behind; some speech was skipped")
        session.wake.set()

    # -- converting -----------------------------------------------------------------------------

    def set_target(self, session: LiveSession, profile_id: uuid.UUID | None) -> None:
        """Choose, switch or clear the voice. The old voice keeps playing until the new is ready."""
        if session.guest:
            raise NotAllowedError("A private link cannot be used to speak in a voice.")
        if profile_id is None:
            self._stop_converting(session)
            return
        with session_factory()() as db:
            member = db.get_one(Member, session.member_id)
            profile = usable_profile(db, member, profile_id)
            voice = self._voice(profile)
            if session.converter is None:
                converter = StreamConverter(
                    self.runtime(),
                    voice,
                    session.sample_rate,
                    self._settings.live(),
                    member.pitch_hz,
                )
                converter.warm_up()
                waiting = session.sample_rate * self._settings.max_backlog_ms // 1000
                with session.lock:
                    session.buffer = BlockBuffer(converter.block, waiting)
                    session.converter = converter
            else:
                with session.lock:
                    session.converter.set_voice(voice)
            self._finish_record(session)
            record = ConversionSession(
                source_member_id=member.id,
                target_voice_profile_id=profile.id,
                model_name=f"{profile.model_name}-{profile.model_version}",
            )
            db.add(record)
            db.commit()
            session.profile_id, session.record_id = profile.id, record.id

    def _stop_converting(self, session: LiveSession) -> None:
        with session.lock:
            converter, session.converter, session.buffer = session.converter, None, None
        self._finish_record(session)
        session.profile_id = None
        if converter and converter.pitch_settled and converter.source_pitch_hz:
            with session_factory()() as db:
                db.execute(
                    update(Member)
                    .where(Member.id == session.member_id)
                    .values(pitch_hz=converter.source_pitch_hz)
                )
                db.commit()

    def _finish_record(self, session: LiveSession) -> None:
        if session.record_id is None:
            return
        with session_factory()() as db:
            db.execute(
                update(ConversionSession)
                .where(ConversionSession.id == session.record_id)
                .values(session_status="ended", ended_at=now())
            )
            db.commit()
        session.record_id = None

    def stop_using(self, profile_id: uuid.UUID, member_id: uuid.UUID | None = None) -> None:
        """Permission ended or the voice was deleted: stop at once, also mid-sentence."""
        for session in list(self._sessions.values()):
            if session.profile_id == profile_id and member_id in (None, session.member_id):
                self._stop_converting(session)
                session.emit(
                    {"type": "voice_ended", "reason": "This voice is no longer available."}
                )
        if member_id is None:
            with self._lock:
                self._voices.pop(profile_id, None)

    def _convert_loop(self, session: LiveSession) -> None:
        while not session.closed:
            session.wake.wait(0.5)
            session.wake.clear()
            try:
                while self._convert_next(session):
                    pass
            except Exception:
                logger.exception("Conversion failed")
                self._stop_converting(session)
                session.emit({"type": "voice_ended", "reason": "Conversion stopped with an error."})

    def _convert_next(self, session: LiveSession) -> bool:
        with session.lock:
            if session.converter is None or session.buffer is None:
                return False
            item = session.buffer.pop()
            if item is None:
                return False
            audio, captured_ms = item
            captured_ms = max(0, round(captured_ms - session.converter.held_back_ms))
            result = session.converter.process(audio)
            sequence, session.out_sequence = session.out_sequence, session.out_sequence + 1
            waiting, dropped = session.buffer.waiting, session.buffer.dropped
            listening = session.converter.source_pitch_hz is None
            block_ms = 1000 * session.converter.block / session.sample_rate
        session.emit(
            write_frame(sequence, captured_ms, result.compute_ms, result.silent, result.audio)
        )
        if not result.silent:
            session.compute_ms.append(result.compute_ms)
        # The first timing is reported at once, so that short sessions are measured too.
        first_timing = not result.silent and len(session.compute_ms) == 1
        if first_timing or time.monotonic() - session.metrics_sent >= _METRICS_EVERY_S:
            session.metrics_sent = time.monotonic()
            self._report(session, waiting, dropped, listening, block_ms)
        return True

    def _report(
        self, session: LiveSession, waiting: int, dropped: int, listening: bool, block_ms: float
    ) -> None:
        median = float(np.median(session.compute_ms)) if session.compute_ms else None
        session.emit(
            {
                "type": "metrics",
                "finding_pitch": listening,
                "compute_ms": median,
                "real_time_factor": median / block_ms if median is not None else None,
                "buffer_ms": 1000 * waiting / session.sample_rate,
                "dropped_chunks": dropped,
            }
        )
        if median is not None and session.record_id is not None:
            with session_factory()() as db:
                db.add(
                    ConversionMetric(
                        session_id=session.record_id,
                        processing_latency=median,
                        end_to_end_latency=session.page_latency_ms,
                        dropped_chunks=dropped,
                    )
                )
                db.commit()

    # -- learning -------------------------------------------------------------------------------

    def refresh_learning(self, member_id: uuid.UUID) -> None:
        """Match running sessions to the member's current choice: learning, paused or withdrawn."""
        with session_factory()() as db:
            profile = db.scalar(select(VoiceProfile).where(VoiceProfile.member_id == member_id))
            wanted = (
                profile is not None
                and has_consent(db, member_id)
                and not profile.learning_paused
                and profile.weights_path is None
                and profile.speech_s < self._settings.max_speech_s
            )
            anchor = np.frombuffer(profile.anchor, "<f4") if profile and profile.anchor else None
        for session in list(self._sessions.values()):
            if session.member_id != member_id:
                continue
            if not wanted:
                session.learner = None
            elif session.learner is None:
                session.learner = self._new_learner(session.sample_rate, anchor)
            session.emit({"type": "learning", "on": session.learner is not None})
        self.on_learning_changed()

    def _new_learner(self, sample_rate: int, anchor: np.ndarray | None) -> VoiceLearner:
        models, settings = self._settings.speech_model_dir, self._settings.learner()
        if self._embedder is None:
            self._embedder = SpeakerEmbedder(models / "wespeaker_en_voxceleb_resnet34_LM.onnx")
        segmenter = SpeechSegmenter(models / "silero_vad.onnx", settings.max_segment_s)
        return VoiceLearner(segmenter, self._embedder, sample_rate, settings, anchor)

    def _learn_loop(self, session: LiveSession) -> None:
        while (audio := session.heard.get()) is not None:
            learner = session.learner
            if learner is None:
                continue
            try:
                for heard in learner.push(audio):
                    self._keep(session, learner, heard)
            except NotAllowedError:
                self.refresh_learning(session.member_id)
            except Exception:
                logger.exception("Learning failed")
                session.learner = None
                session.emit({"type": "learning", "on": False})

    def _keep(self, session: LiveSession, learner: VoiceLearner, heard: Heard) -> None:
        if session.learner is not learner:  # paused or withdrawn while this was being checked
            return
        total = None
        if heard.verdict == Verdict.KEPT and heard.clips and learner.anchor is not None:
            with session_factory()() as db:
                total = save_clips(
                    db, self._storage, session.member_id, heard.clips, learner.anchor,
                    self._settings.max_speech_s,
                )  # fmt: skip
            self.on_clips_saved()
            self.on_learning_changed()
            if total >= self._settings.max_speech_s:
                self.refresh_learning(session.member_id)
        session.emit(
            {
                "type": "heard",
                "verdict": heard.verdict,
                "seconds": round(heard.seconds, 1),
                "total_seconds": total,
            }
        )
