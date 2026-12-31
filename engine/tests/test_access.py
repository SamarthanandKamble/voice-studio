"""Consent, sharing, deletion and sign-in."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from studio.db import session_factory
from studio.main import app
from studio.models import Member, VoiceClip, VoiceProfile
from studio.profiles import NotAllowedError, save_clips
from studio.voice.learner import Clip


def clip(seconds: float = 6.0) -> Clip:
    import numpy as np

    audio = np.zeros(int(16_000 * seconds), dtype=np.float32)
    return Clip(audio, 16_000, audio)


def anchor():
    import numpy as np

    return np.ones(4, dtype=np.float32)


def files(parts) -> set[str]:
    return {p.name for p in (parts.settings.data_dir / "files").rglob("*") if p.is_file()}


def test_nothing_is_reachable_without_signing_in(engine_app):
    stranger = TestClient(app, base_url="http://localhost")
    for path in ("/api/me", "/api/my-voice", "/api/voices", "/api/members"):
        assert stranger.get(path).status_code == 401


def test_other_websites_are_refused(person):
    headers = {"origin": "https://example.com"}
    someone = person()
    assert someone.http.delete("/api/my-voice", headers=headers).status_code == 403
    assert someone.http.get("/api/me", headers={"host": "example.com"}).status_code == 400


def test_sign_in(person):
    someone = person()
    http = TestClient(app, base_url="http://localhost")
    wrong = {"name": someone.name, "password": "wrong password"}
    assert http.post("/api/session", json=wrong).status_code == 401
    right = {"name": someone.name.upper(), "password": "a good password"}
    assert http.post("/api/session", json=right).status_code == 200
    assert http.get("/api/me").json()["name"] == someone.name


def test_a_voice_is_private_until_its_owner_shares_it(person, parts):
    owner, friend, other = person(), person(), person()
    owner.agree()
    owner.give_voice(parts)
    voice = str(owner.profile_id)
    assert owner.voices() == [voice]
    assert friend.voices() == []
    assert friend.http.get(f"/api/voices/{voice}/reference").status_code == 404

    assert owner.http.put(f"/api/my-voice/shared-with/{friend.id}").status_code == 204
    assert friend.voices() == [voice]
    assert friend.http.get(f"/api/voices/{voice}/reference").status_code == 200
    assert other.voices() == []

    assert owner.http.delete(f"/api/my-voice/shared-with/{friend.id}").status_code == 204
    assert friend.voices() == []


def test_nothing_is_saved_without_consent_or_while_paused(person, parts):
    someone = person()
    with session_factory()() as db:
        with pytest.raises(NotAllowedError):
            save_clips(db, parts.storage, someone.id, [clip()], anchor(), 1200)
        someone.agree()
        someone.http.put("/api/my-voice/paused", json={"paused": True})
        with pytest.raises(NotAllowedError):
            save_clips(db, parts.storage, someone.id, [clip()], anchor(), 1200)
    assert someone.http.get("/api/my-voice").json()["speech_seconds"] == 0


def test_consent_to_an_old_statement_is_refused(person):
    response = person().http.post("/api/my-voice/consent", json={"version": "old"})
    assert response.status_code == 409


def test_deleting_a_voice_removes_every_file_and_all_access(person, parts):
    before = files(parts)
    owner, friend = person(), person()
    owner.agree()
    with session_factory()() as db:
        save_clips(db, parts.storage, owner.id, [clip(), clip()], anchor(), 1200)
    owner.give_voice(parts)
    owner.http.put(f"/api/my-voice/shared-with/{friend.id}")
    assert len(files(parts) - before) == 4  # two clips, the reference, the voice

    assert owner.http.delete("/api/my-voice").status_code == 204
    assert files(parts) == before
    assert friend.voices() == []
    mine = owner.http.get("/api/my-voice").json()
    assert (mine["consent"], mine["status"], mine["speech_seconds"]) == (False, "off", 0)
    with session_factory()() as db:
        assert (
            db.scalars(select(VoiceClip).where(VoiceClip.profile_id == owner.profile_id)).all()
            == []
        )


def test_deleting_the_account_removes_the_member(person, parts):
    someone = person()
    someone.agree()
    someone.give_voice(parts)
    before = files(parts)
    assert someone.http.delete("/api/me").status_code == 204
    assert len(before - files(parts)) == 2
    with session_factory()() as db:
        assert db.get(Member, someone.id) is None
        assert db.scalar(select(VoiceProfile).where(VoiceProfile.member_id == someone.id)) is None
    assert someone.http.get("/api/me").status_code == 401


def test_stored_files_are_encrypted_and_bound_to_their_name(parts):
    from cryptography.exceptions import InvalidTag

    one, two = f"clips/{uuid.uuid4()}.flac", f"clips/{uuid.uuid4()}.flac"
    parts.storage.put(one, b"my voice")
    root = parts.settings.data_dir / "files"
    raw = (root / one).read_bytes()
    assert b"my voice" not in raw
    (root / two).write_bytes(raw)
    with pytest.raises(InvalidTag):
        parts.storage.get(two)
    with pytest.raises(ValueError):
        parts.storage.get("../studio.db")
    parts.storage.delete(one)
    parts.storage.delete(two)


def test_a_test_voice_is_open_to_all_and_is_not_a_person(person, parts, tmp_path):
    import numpy as np
    import soundfile as sf

    from scripts.add_test_voice import add, remove

    before = files(parts)
    for name in ("a.pth", "a.index"):
        (tmp_path / name).write_bytes(b"voice")
    sf.write(tmp_path / "a.wav", np.zeros(16_000), 16_000)
    paths = [tmp_path / n for n in ("a.pth", "a.index", "a.wav")]
    voice = str(add("Test voice", *paths, 129.0, "Openly licensed"))

    someone = person()
    assert [v["licence"] for v in someone.http.get("/api/voices").json()] == ["Openly licensed"]
    assert someone.http.get(f"/api/voices/{voice}/reference").status_code == 200
    assert "Test voice" not in [m["name"] for m in someone.http.get("/api/members").json()]
    for password in ("", "anything"):
        body = {"name": "Test voice", "password": password}
        assert someone.http.post("/api/session", json=body).status_code == 401

    remove("Test voice")
    assert someone.voices() == [] and files(parts) == before
