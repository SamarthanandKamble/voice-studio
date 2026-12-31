"""Learning from a meeting: the page sends what the call sounds like, and only the speech of
friends who agreed through their private link is kept."""

import logging
import queue
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import select

from studio.config import Settings
from studio.db import session_factory
from studio.live import BusyError, LiveManager
from studio.models import Invitation, VoiceProfile
from studio.profiles import (
    GUEST_CONSENT_VERSION,
    NotAllowedError,
    has_consent,
    save_clips,
)
from studio.storage import Storage
from studio.voice.meeting import MeetingHeard, MeetingListener, SplitterProcess
from studio.voice.speech import Samples, SpeakerEmbedder, SpeechSegmenter

logger = logging.getLogger(__name__)
_BACKLOG = 6000  # two minutes of 20 ms frames


@dataclass
class _Friend:
    name: str
    anchor: Samples
    speech_s: float


@dataclass(eq=False)
class Meeting:
    member_id: uuid.UUID
    sample_rate: int
    send: Callable[[dict[str, Any]], None]
    listener: MeetingListener
    splitter: SplitterProcess
    friends: dict[uuid.UUID, _Friend] = field(default_factory=dict)
    others_s: float = 0.0
    skipped: int = 0
    closed: bool = False
    audio: queue.Queue[Samples | None] = field(
        default_factory=lambda: queue.Queue(maxsize=_BACKLOG)
    )


class MeetingManager:
    def __init__(self, settings: Settings, storage: Storage, live: LiveManager) -> None:
        self._settings, self._storage, self._live = settings, storage, live
        self._meeting: Meeting | None = None
        self._lock = threading.Lock()
        live.on_learning_changed = self.refresh

    @property
    def active(self) -> bool:
        return self._meeting is not None

    def listens_for(self, friend_id: uuid.UUID) -> bool:
        meeting = self._meeting
        return meeting is not None and friend_id in meeting.friends

    def open(
        self, member_id: uuid.UUID, sample_rate: int, send: Callable[[dict[str, Any]], None]
    ) -> Meeting:
        with self._lock:
            if self._meeting is not None:
                raise BusyError("This computer is already learning from a meeting.")
            models, settings = self._settings.speech_model_dir, self._settings.meeting()
            embedding = models / "wespeaker_en_voxceleb_resnet34_LM.onnx"
            splitter = SplitterProcess(models / "pyannote_segmentation_3_0.onnx", embedding)
            listener = MeetingListener(
                SpeechSegmenter(models / "silero_vad.onnx", settings.max_segment_s),
                splitter,
                SpeakerEmbedder(embedding),
                sample_rate,
                settings,
            )
            meeting = Meeting(member_id, sample_rate, send, listener, splitter)
            self._meeting = meeting
        self._live.on_started()
        self.refresh()
        threading.Thread(target=self._listen, args=(meeting,), daemon=True).start()
        return meeting

    def close(self, meeting: Meeting) -> None:
        with self._lock:
            if self._meeting is not meeting:
                return
            self._meeting = None
        meeting.closed = True
        while True:  # what has not been looked at yet is thrown away
            try:
                meeting.audio.get_nowait()
            except queue.Empty:
                break
        meeting.audio.put(None)
        meeting.splitter.close()

    def close_for(self, member_id: uuid.UUID) -> None:
        if (meeting := self._meeting) and meeting.member_id == member_id:
            self.close(meeting)
            meeting.send({"type": "ended"})

    def close_all(self) -> None:
        if meeting := self._meeting:
            self.close(meeting)

    def push(self, meeting: Meeting, audio: Samples) -> None:
        try:
            meeting.audio.put_nowait(audio)
        except queue.Full:
            meeting.skipped += 1
            if meeting.skipped % 500 == 1:
                logger.warning("Learning from the meeting fell behind; some of it was skipped")

    def refresh(self) -> None:
        """Somebody agreed, paused, withdrew or has been learned: look again who to listen for."""
        if (meeting := self._meeting) is None:
            return
        with session_factory()() as db:
            friends = {
                invitation.guest_id: _Friend(
                    invitation.guest.name,
                    np.frombuffer(invitation.guest.profile.anchor or b"", "<f4"),
                    invitation.guest.profile.speech_s,
                )
                for invitation in db.scalars(
                    select(Invitation)
                    .join(VoiceProfile, VoiceProfile.member_id == Invitation.guest_id)
                    .where(
                        Invitation.inviter_id == meeting.member_id,
                        VoiceProfile.learning_paused.is_(False),
                        VoiceProfile.anchor.is_not(None),
                        VoiceProfile.weights_path.is_(None),
                        VoiceProfile.speech_s < self._settings.max_speech_s,
                    )
                )
                if has_consent(db, invitation.guest_id, GUEST_CONSENT_VERSION)
            }
        meeting.friends = friends
        meeting.listener.friends = {f: friend.anchor for f, friend in friends.items()}
        meeting.send(
            {
                "type": "friends",
                "friends": [
                    {"id": f, "name": friend.name, "speech_seconds": friend.speech_s}
                    for f, friend in friends.items()
                ],
            }
        )

    def _listen(self, meeting: Meeting) -> None:
        while (audio := meeting.audio.get()) is not None and not meeting.closed:
            try:
                for heard in meeting.listener.push(audio):
                    self._keep(meeting, heard)
            except Exception:
                if not meeting.closed:
                    logger.exception("Learning from the meeting failed")
                    self.close(meeting)
                    meeting.send({"type": "error", "message": "Learning stopped with an error."})
                    meeting.send({"type": "ended"})
                return

    def _keep(self, meeting: Meeting, heard: MeetingHeard) -> None:
        friend = meeting.friends.get(heard.friend) if heard.friend else None
        if meeting.closed:
            return
        if heard.friend and friend and heard.clips:
            try:
                with session_factory()() as db:
                    total = save_clips(
                        db, self._storage, heard.friend, heard.clips, friend.anchor,
                        self._settings.max_speech_s,
                    )  # fmt: skip
            except NotAllowedError:  # paused or withdrawn while this was being checked
                self.refresh()
                return
            self._live.on_clips_saved()
            friend.speech_s = total
            meeting.send(
                {
                    "type": "heard",
                    "friend": heard.friend,
                    "seconds": round(heard.seconds, 1),
                    "speech_seconds": total,
                }
            )
            if total >= self._settings.max_speech_s:
                self.refresh()
        elif heard.friend is None:
            meeting.others_s += heard.seconds
            meeting.send({"type": "ignored", "total_seconds": round(meeting.others_s, 1)})
