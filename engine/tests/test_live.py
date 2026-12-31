"""The live connection, with the real networks and recorded speech."""

import struct
import time

import numpy as np
import pytest
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from studio.config import get_settings
from studio.db import session_factory
from studio.models import ConversionMetric, ConversionSession, VoiceClip
from tests.samples import RATE, base_voice, speech

settings = get_settings()
pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (settings.rvc_dir / "assets" / "pretrained_v2" / "f0G40k.pth").is_file(),
        reason="models missing",
    ),
]
CHUNK = 960


class Page:
    """What the browser page does, over a test connection."""

    def __init__(self, socket) -> None:
        self.socket, self.sequence = socket, 0
        self.audio: list[tuple[int, int, np.ndarray]] = []

    def start(self, **extra):
        self.socket.send_json({"type": "start", "sample_rate": RATE, **extra})
        return self.socket.receive_json()

    def until(self, kind: str) -> dict:
        while True:
            message = self.socket.receive()
            if message["type"] == "websocket.close":
                raise WebSocketDisconnect(message["code"])
            if (data := message.get("bytes")) is not None:
                sequence, _, _, flags = struct.unpack_from("<IIfI", data)
                self.audio.append((sequence, flags, np.frombuffer(data[16:], "<i2")))
                if kind == "audio":
                    return {}
                continue
            import json

            event = json.loads(message["text"])
            if event["type"] == kind:
                return event
            assert event["type"] != "error" or kind == "error", event

    def choose(self, profile_id) -> None:
        self.socket.send_json({"type": "target", "profile_id": str(profile_id)})

    def speak(self, audio: np.ndarray) -> None:
        pcm = (audio * 32767).astype("<i2")
        for start in range(0, pcm.size - CHUNK + 1, CHUNK):
            header = struct.pack("<II", self.sequence, self.sequence * 20)
            self.socket.send_bytes(header + pcm[start : start + CHUNK].tobytes())
            self.sequence += 1


def connect(someone, **options):
    return someone.http.websocket_connect("ws://localhost/api/live", **options)


@pytest.fixture
def pair(person, parts):
    """An owner with a trained voice, and a friend who may use it."""
    owner, friend = person(), person()
    owner.agree()
    owner.give_voice(parts, base_voice(settings.rvc_dir), 200.0)
    owner.http.put(f"/api/my-voice/shared-with/{friend.id}")
    yield owner, friend
    parts.live.close_all()


def test_speaking_with_a_shared_voice(pair):
    owner, friend = pair
    with connect(friend) as socket:
        page = Page(socket)
        assert page.start()["type"] == "ready"
        page.choose(owner.profile_id)
        page.until("target_ready")
        audio = speech("en_male")
        for second in range(6):
            page.speak(audio[RATE * second : RATE * (second + 1)])
            for _ in range(2):
                page.until("audio")
        assert [a[0] for a in page.audio] == list(range(12))
        assert all(flags & 1 for _, flags, _ in page.audio)  # labelled as AI-converted
        assert any(not flags & 2 and samples.any() for _, flags, samples in page.audio)
        socket.send_json({"type": "stop"})
        with pytest.raises(WebSocketDisconnect):
            page.until("never")
    with session_factory()() as db:
        record = db.scalar(
            select(ConversionSession).where(ConversionSession.source_member_id == friend.id)
        )
        assert record.session_status == "ended" and record.ended_at
        metrics = db.scalars(
            select(ConversionMetric).where(ConversionMetric.session_id == record.id)
        ).all()
        assert metrics and metrics[0].processing_latency > 0


def test_a_voice_that_was_not_shared_is_refused(pair, person):
    owner, _ = pair
    with connect(person()) as socket:
        page = Page(socket)
        page.start()
        page.choose(owner.profile_id)
        assert "not allowed" in page.until("error")["message"]


def test_taking_back_permission_stops_the_voice_mid_sentence(pair):
    owner, friend = pair
    with connect(friend) as socket:
        page = Page(socket)
        page.start()
        page.choose(owner.profile_id)
        page.until("target_ready")
        page.speak(speech("en_male")[: RATE * 1])
        page.until("audio")
        owner.http.delete(f"/api/my-voice/shared-with/{friend.id}")
        page.until("voice_ended")
        page.audio.clear()
        page.speak(speech("en_male")[: RATE * 1])
        page.choose(owner.profile_id)
        page.until("error")
        assert page.audio == []


def test_a_slow_computer_skips_audio_instead_of_falling_ever_further_behind(pair, monkeypatch):
    from studio.voice.converter import StreamConverter

    owner, friend = pair
    convert = StreamConverter.process

    def slowly(self, audio):
        time.sleep(1.0)
        return convert(self, audio)

    with connect(friend) as socket:
        page = Page(socket)
        page.start()
        page.choose(owner.profile_id)
        page.until("target_ready")
        monkeypatch.setattr(StreamConverter, "process", slowly)
        audio = np.tile(speech("en_male"), 2)
        for start in range(0, RATE * 5, RATE // 2):
            page.speak(audio[start : start + RATE // 2])
            time.sleep(0.4)
        assert page.until("metrics")["type"] == "metrics"
        while (event := page.until("metrics"))["dropped_chunks"] == 0:
            pass
        assert event["buffer_ms"] <= 1000


def test_a_dropped_connection_can_be_resumed_but_not_by_someone_else(pair, parts):
    owner, friend = pair
    with connect(friend) as socket:
        page = Page(socket)
        session = page.start()["session_id"]
        page.choose(owner.profile_id)
        page.until("target_ready")
    with connect(owner) as socket:
        message = Page(socket).start(resume=session)
        assert message["type"] == "error" and "already running" in message["message"]
    with connect(friend) as socket:
        page = Page(socket)
        ready = page.start(resume=session)
        assert ready["resumed"] and ready["profile_id"] == str(owner.profile_id)
    time.sleep(1.8)
    assert not parts.live.active  # nobody came back, so it ended


def test_unknown_visitors_and_other_websites_cannot_connect(engine_app, person):
    from fastapi.testclient import TestClient

    from studio.main import app

    with pytest.raises(WebSocketDisconnect) as refused:
        TestClient(app).websocket_connect("ws://localhost/api/live").__enter__()
    assert refused.value.code == 4401
    with pytest.raises(WebSocketDisconnect) as refused:
        connect(person(), headers={"origin": "https://example.com"}).__enter__()
    assert refused.value.code == 4403


def test_learning_runs_by_itself_and_stops_the_moment_it_is_paused(person, parts):
    someone = person()
    speaking = np.concatenate([speech("hi_male"), np.zeros(RATE, np.float32)])

    def saved() -> int:
        with session_factory()() as db:
            clips = select(VoiceClip).where(VoiceClip.profile_id == someone.profile_id)
            return len(db.scalars(clips).all())

    with connect(someone) as socket:
        page = Page(socket)
        assert page.start()["learning"] is False  # no consent yet
        page.speak(speaking)
        someone.agree()
        assert page.until("learning")["on"] is True
        page.speak(speaking)
        page.speak(speaking)
        while page.until("heard")["total_seconds"] is None:
            pass
        kept = saved()
        assert kept >= 2
        someone.http.put("/api/my-voice/paused", json={"paused": True})
        assert page.until("learning")["on"] is False
        page.speak(speaking)
        socket.send_json({"type": "stop"})
        with pytest.raises(WebSocketDisconnect):
            page.until("never")
        assert saved() == kept
    parts.live.close_all()
