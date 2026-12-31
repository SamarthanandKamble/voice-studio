"""Tests run against a throwaway folder and database. Set DATABASE_URL to test PostgreSQL."""

import base64
import os
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="voice-studio-test-")
os.environ["SECRET_KEY"] = "test-signing-key-that-is-long-enough"
os.environ["STORAGE_KEY"] = base64.b64encode(bytes(32)).decode()
os.environ["AUTO_TRAIN"] = "false"
os.environ["RESUME_SECONDS"] = "1"
os.environ["BLOCK_MS"] = "500"  # a plain CPU keeps up with this
os.environ["DEVICE"] = "cpu"

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from studio.db import session_factory
from studio.main import app
from studio.models import Member, ProfileStatus
from studio.profiles import CONSENT_VERSION
from studio.services import Services


@pytest.fixture(scope="session")
def engine_app() -> Iterator[TestClient]:
    with TestClient(app, base_url="http://localhost") as client:
        yield client


@pytest.fixture
def parts(engine_app: TestClient) -> Services:
    return app.state.services


class Person:
    """A signed-in member in their own browser."""

    def __init__(self) -> None:
        self.name = f"Member {uuid.uuid4().hex[:8]}"
        self.http = TestClient(app, base_url="http://localhost")
        body = {"name": self.name, "password": "a good password"}
        response = self.http.post("/api/members", json=body)
        assert response.status_code == 201, response.text
        self.id = uuid.UUID(response.json()["id"])
        self.profile_id = uuid.UUID(self.http.get("/api/my-voice").json()["profile_id"])

    def agree(self) -> None:
        body = {"version": CONSENT_VERSION}
        assert self.http.post("/api/my-voice/consent", json=body).status_code == 204

    def give_voice(self, parts: Services, weights: bytes = b"voice", pitch: float = 130.0) -> None:
        """Skip the training: store a finished voice as the trainer would."""
        with session_factory()() as db:
            profile = db.get_one(Member, self.id).profile
            profile.weights_path = f"voices/{profile.id}.pth"
            profile.reference_audio_path = f"references/{profile.id}.flac"
            profile.profile_status, profile.pitch_hz = ProfileStatus.READY, pitch
            parts.storage.put(profile.weights_path, weights)
            parts.storage.put(profile.reference_audio_path, b"clip")
            db.commit()

    def voices(self) -> list[str]:
        return [v["profile_id"] for v in self.http.get("/api/voices").json()]


@pytest.fixture
def person(engine_app: TestClient) -> type[Person]:
    return Person
