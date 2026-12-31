"""What a friend can do with a private link, and what nobody can do without one."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from studio import guest
from studio.config import get_settings
from studio.db import session_factory
from studio.models import Invitation, Member, VoiceGrant, now
from studio.profiles import GUEST_CONSENT_VERSION
from studio.security import COOKIE

ADDRESS = "https://friends.test"
FROM_PAGE = {"origin": ADDRESS}


@pytest.fixture
def links_on(engine_app, parts, monkeypatch):
    monkeypatch.setattr(get_settings(), "public_address", ADDRESS)
    guest.app.state.services = parts


def invite(member, name=None) -> tuple[str, str]:
    """Returns the invitation's id and the secret in the link."""
    name = name or f"Friend {uuid.uuid4().hex[:8]}"
    made = member.http.post("/api/invitations", json={"name": name})
    assert made.status_code == 201, made.text
    address, token = made.json()["link"].split("/#")
    assert address == ADDRESS
    items = member.http.get("/api/invitations").json()["items"]
    return next(i["id"] for i in items if i["name"] == name), token


def visitor(token=None) -> TestClient:
    client = TestClient(guest.app, base_url=ADDRESS, headers=FROM_PAGE)
    if token is not None:
        assert client.post("/api/session", json={"token": token}).status_code == 204
    return client


def agree(client) -> None:
    body = {"version": GUEST_CONSENT_VERSION}
    assert client.post("/api/consent", json=body).status_code == 204


def test_links_are_off_unless_turned_on(person):
    someone = person()
    assert someone.http.get("/api/invitations").json() == {"enabled": False, "items": []}
    assert someone.http.post("/api/invitations", json={"name": "Meera"}).status_code == 409


def test_agreeing_lets_only_the_inviter_use_the_voice(links_on, person):
    asha, ravi = person(), person()
    invitation, token = invite(asha)
    friend = visitor(token)
    state = friend.get("/api/state").json()
    assert state["inviter"] == asha.name and not state["agreed"]
    assert asha.name in state["statement"] and "meetings" in state["statement"]
    agree(friend)
    assert friend.get("/api/state").json()["agreed"]
    with session_factory()() as db:
        guest_id = db.get_one(Invitation, uuid.UUID(invitation)).guest_id
        profile = db.get_one(Member, guest_id).profile
        allowed = db.scalars(
            select(VoiceGrant.member_id).where(VoiceGrant.profile_id == profile.id)
        )
        assert allowed.all() == [asha.id]
    assert state["name"] not in [m["name"] for m in ravi.http.get("/api/members").json()]


def test_the_door_opens_only_with_the_link(links_on, person):
    stranger = visitor()
    assert stranger.post("/api/session", json={"token": "guess"}).status_code == 401
    assert stranger.get("/api/state").status_code == 401
    assert stranger.delete("/api/me").status_code == 401
    # None of the app itself is behind this door, not even for a member.
    member = person()
    stranger.cookies.set(COOKIE, member.http.cookies[COOKIE])
    for path in ("/api/me", "/api/voices", "/api/my-voice", "/api/members", "/api/invitations"):
        assert stranger.get(path).status_code in (404, 405)
    stranger.cookies.set(guest.COOKIE, member.http.cookies[COOKIE])
    assert stranger.get("/api/state").status_code == 401


def test_a_stranger_cannot_send_large_requests(links_on):
    stranger = visitor()
    assert stranger.post("/api/session", content=b"x" * 20_000).status_code == 413
    endless = (b"x" for _ in range(3))
    assert stranger.post("/api/session", content=endless).status_code == 413


def test_a_friends_cookie_does_not_open_the_app(links_on, person):
    _, token = invite(person())
    friend, app_visitor = visitor(token), person().http
    app_visitor.cookies.clear()
    app_visitor.cookies.set(COOKIE, friend.cookies[guest.COOKIE])
    assert app_visitor.get("/api/me").status_code == 401


def test_other_websites_and_addresses_are_refused(links_on, person):
    _, token = invite(person())
    friend = visitor(token)
    body = {"version": GUEST_CONSENT_VERSION}
    for origin in ("https://example.com", "null", ""):
        refused = friend.post("/api/consent", json=body, headers={"origin": origin})
        assert refused.status_code == 403
    assert friend.get("/api/state", headers={"host": "example.com"}).status_code == 400
    agree(friend)
    with pytest.raises(WebSocketDisconnect) as closed:
        friend.websocket_connect(
            "wss://friends.test/api/live", headers={"origin": "https://example.com"}
        ).__enter__()
    assert closed.value.code == 4403


def test_the_microphone_needs_agreement_first(links_on, person):
    _, token = invite(person())
    with pytest.raises(WebSocketDisconnect) as closed:
        visitor(token).websocket_connect("wss://friends.test/api/live").__enter__()
    assert closed.value.code == 4403


def test_a_friend_can_never_speak_in_a_voice(links_on, person, parts):
    asha = person()
    asha.agree()
    asha.give_voice(parts)
    _, token = invite(asha)
    friend = visitor(token)
    agree(friend)
    with friend.websocket_connect("wss://friends.test/api/live") as socket:
        socket.send_json({"type": "start", "sample_rate": 48000})
        assert socket.receive_json()["type"] == "ready"
        socket.send_json({"type": "target", "profile_id": str(asha.profile_id)})
        assert socket.receive_json()["type"] == "target_loading"
        assert "cannot be used" in socket.receive_json()["message"]
        socket.send_json({"type": "stop"})
    parts.live.close_all()


def test_a_new_link_or_the_end_date_ends_the_old_one(links_on, person):
    asha = person()
    invitation, token = invite(asha)
    friend = visitor(token)
    new = asha.http.post(f"/api/invitations/{invitation}/link").json()["link"].split("/#")[1]
    assert friend.get("/api/state").status_code == 401
    assert visitor().post("/api/session", json={"token": token}).status_code == 401
    with session_factory()() as db:
        db.get_one(Invitation, uuid.UUID(invitation)).expires_at = now()
        db.commit()
    assert visitor().post("/api/session", json={"token": new}).status_code == 401


def test_only_the_inviter_can_change_an_invitation(links_on, person):
    invitation, _ = invite(person())
    other = person().http
    assert other.post(f"/api/invitations/{invitation}/link").status_code == 404
    assert other.delete(f"/api/invitations/{invitation}").status_code == 404


@pytest.mark.parametrize("by_friend", [True, False])
def test_deleting_removes_the_friend_and_the_link(links_on, person, parts, by_friend):
    asha = person()
    invitation, token = invite(asha)
    friend = visitor(token)
    agree(friend)
    with session_factory()() as db:
        guest_id = db.get_one(Invitation, uuid.UUID(invitation)).guest_id
        profile = db.get_one(Member, guest_id).profile
        profile.reference_audio_path = key = f"references/{profile.id}.flac"
        parts.storage.put(key, b"clip")
        db.commit()
    if by_friend:
        assert friend.delete("/api/me").status_code == 204
    else:
        assert asha.http.delete(f"/api/invitations/{invitation}").status_code == 204
    with session_factory()() as db:
        assert db.get(Member, guest_id) is None
    with pytest.raises(FileNotFoundError):
        parts.storage.get(key)
    assert visitor().post("/api/session", json={"token": token}).status_code == 401
    assert asha.http.get("/api/invitations").json()["items"] == []
