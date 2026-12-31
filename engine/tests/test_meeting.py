"""Learning from a made-up meeting between two friends who agreed and two people who did not."""

import struct
import uuid

import numpy as np
import pytest
import soxr
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from studio import guest
from studio.config import get_settings
from studio.db import session_factory
from studio.main import app
from studio.models import Consent, Invitation, Member, VoiceClip
from studio.profiles import give_consent
from studio.voice.speech import SpeakerEmbedder, decode
from tests.samples import RATE, speech
from tests.test_private_link import agree, invite, links_on, visitor  # noqa: F401

MODELS = get_settings().speech_model_dir
VOICES = MODELS / "wespeaker_en_voxceleb_resnet34_LM.onnx"
pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (MODELS / "pyannote_segmentation_3_0.onnx").is_file(), reason="models missing"
    ),
]
QUIET = np.zeros(RATE, np.float32)


def sound_of(name: str) -> np.ndarray:
    return SpeakerEmbedder(VOICES).embed(soxr.resample(speech(name), RATE, 16_000))


class Friend:
    """Someone who opened their link and agreed, and whose sentence was already heard."""

    def __init__(self, inviter, clip: str) -> None:
        invitation, token = invite(inviter)
        self.page = visitor(token)
        agree(self.page)
        with session_factory()() as db:
            self.id = db.get_one(Invitation, uuid.UUID(invitation)).guest_id
            db.get_one(Member, self.id).profile.anchor = sound_of(clip).tobytes()
            db.commit()

    def saved(self) -> list[str]:
        with session_factory()() as db:
            profile = db.get_one(Member, self.id).profile.id
            clips = db.scalars(select(VoiceClip).where(VoiceClip.profile_id == profile)).all()
            return [clip.path for clip in clips]


def meeting(someone, **options):
    return someone.http.websocket_connect("ws://localhost/api/meeting", **options)


def start(socket) -> list[str]:
    socket.send_json({"type": "start", "sample_rate": RATE})
    return names(socket.receive_json())


def names(message) -> list[str]:
    assert message["type"] == "friends", message
    return sorted(f["id"] for f in message["friends"])


def play(socket, *sounds: np.ndarray) -> None:
    pcm = (np.concatenate([np.concatenate([s, QUIET]) for s in sounds]) * 32767).astype("<i2")
    for i in range(0, pcm.size - 959, 960):
        socket.send_bytes(struct.pack("<II", i // 960, i // 48) + pcm[i : i + 960].tobytes())


def test_only_friends_who_agreed_are_learned(links_on, person, parts):  # noqa: F811
    asha = person()
    meera, dev = Friend(asha, "hi_female"), Friend(asha, "hi_male")
    talking_over = speech("mr_female")[: RATE * 5] + speech("hi_male")[: RATE * 5]
    with meeting(asha) as socket:
        assert start(socket) == sorted([str(meera.id), str(dev.id)])
        play(
            socket, speech("en_male"), speech("hi_female"), speech("mr_female"),
            speech("hi_male"), talking_over, speech("en_male"),
        )  # fmt: skip
        heard, ignored = {str(meera.id): 0.0, str(dev.id): 0.0}, 0.0
        while ignored < 14:  # until the last stranger has been heard
            message = socket.receive_json()
            if message["type"] == "heard":
                heard[message["friend"]] += message["seconds"]
            elif message["type"] == "ignored":
                ignored = message["total_seconds"]
    assert not parts.meetings.active
    embedder = SpeakerEmbedder(VOICES)
    for friend, clip in ((meera, "hi_female"), (dev, "hi_male")):
        keys = friend.saved()
        assert keys and heard[str(friend.id)] > 5
        for key in keys:
            audio, rate = decode(parts.storage.get(key))
            sound = embedder.embed(soxr.resample(audio, rate, 16_000))
            scores = {
                n: sound @ sound_of(n) for n in ("en_male", "mr_female", "hi_female", "hi_male")
            }
            assert max(scores, key=scores.get) == clip, scores


def test_pausing_or_deleting_ends_it_during_the_meeting(links_on, person):  # noqa: F811
    asha = person()
    meera, dev = Friend(asha, "hi_female"), Friend(asha, "hi_male")
    with meeting(asha) as socket:
        start(socket)
        assert meera.page.get("/api/state").json()["in_meeting"]  # the friend can see it too
        assert meera.page.put("/api/paused", json={"paused": True}).status_code == 204
        assert names(socket.receive_json()) == [str(dev.id)]
        assert dev.page.delete("/api/me").status_code == 204
        while names(socket.receive_json()) != []:
            pass
        play(socket, speech("hi_female"), speech("hi_male"))
        ignored = 0.0
        while ignored < 8:
            message = socket.receive_json()
            assert message["type"] in ("friends", "ignored"), message
            ignored = message.get("total_seconds", ignored)
    assert meera.saved() == []


def test_other_members_and_other_peoples_friends_are_not_listened_for(links_on, person):  # noqa: F811
    asha, ravi = person(), person()
    Friend(ravi, "hi_male")
    # Agreeing to one's own microphone is not agreeing to be learned from a meeting.
    member_only = Friend(asha, "hi_female")
    with session_factory()() as db:
        for consent in db.scalars(select(Consent).where(Consent.member_id == member_only.id)):
            db.delete(consent)
        db.commit()
        give_consent(db, db.get_one(Member, member_only.id))
    with meeting(asha) as socket:
        assert start(socket) == []


def test_only_a_member_on_the_apps_own_page_can_start_it(links_on, person):  # noqa: F811
    asha = person()
    with pytest.raises(WebSocketDisconnect) as closed:
        TestClient(app).websocket_connect("ws://localhost/api/meeting").__enter__()
    assert closed.value.code == 4401
    with pytest.raises(WebSocketDisconnect) as closed:
        meeting(asha, headers={"origin": "https://example.com"}).__enter__()
    assert closed.value.code == 4403
    with pytest.raises(WebSocketDisconnect):
        TestClient(guest.app, base_url="https://friends.test").websocket_connect(
            "wss://friends.test/api/meeting"
        ).__enter__()
    with meeting(asha) as socket:
        start(socket)
        with meeting(person()) as second:
            second.send_json({"type": "start", "sample_rate": RATE})
            assert "already" in second.receive_json()["message"]
