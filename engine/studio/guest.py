"""The door for friends on a private link. It listens on its own port, the only one opened to the
outside, and knows nothing but this: agree, teach your voice, pause, delete.
"""

import logging
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import jwt
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.requests import HTTPConnection
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from studio.api.invitations import hash_token
from studio.api.live import serve
from studio.api.members import remove_member
from studio.config import PAGE_DIR, Settings, get_settings
from studio.db import get_db, session_factory
from studio.models import Invitation, VoiceGrant, now
from studio.profiles import (
    GUEST_CONSENT_TEXT,
    GUEST_CONSENT_VERSION,
    give_consent,
    has_consent,
)
from studio.security import PAGE_HEADERS
from studio.services import Services, services
from studio.storage import signing_key

logger = logging.getLogger(__name__)
COOKIE = "voice_studio_guest"
_AUDIENCE = "guest"  # keeps a guest's cookie from ever passing as a member's
_MAX_BODY = 10_000
_LINK_ENDED = "This link has ended. Ask your friend for a new one."

app = FastAPI(title="Voice Studio private links", docs_url=None, redoc_url=None, openapi_url=None)


def _expected_hosts() -> set[str]:
    return {urlsplit(get_settings().public_address or "").netloc}


def _same_page(connection: HTTPConnection, *, required: bool) -> bool:
    origin = connection.headers.get("origin")
    return (origin is None and not required) or origin == get_settings().public_address


def _small(request: Request) -> bool:
    """Nothing here needs more than a few lines, so a stranger cannot fill the memory."""
    size = request.headers.get("content-length", "0")
    return (
        "transfer-encoding" not in request.headers and size.isdecimal() and int(size) <= _MAX_BODY
    )


@app.middleware("http")
async def _guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response: Response
    if request.headers.get("host") not in _expected_hosts():
        response = JSONResponse({"detail": "Unknown address."}, 400)
    elif request.method not in ("GET", "HEAD") and not _same_page(request, required=True):
        response = JSONResponse({"detail": "This page may not do that."}, 403)
    elif not _small(request):
        response = JSONResponse({"detail": "Too much was sent."}, 413)
    else:
        response = await call_next(request)
    response.headers.update(PAGE_HEADERS)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _usable(db: Session, token_hash: str) -> Invitation | None:
    invitation = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash))
    if invitation is None:
        return None
    alive = invitation.expires_at > now() or has_consent(db, invitation.guest_id)
    return invitation if alive else None


def current_invitation(connection: HTTPConnection, db: Session = Depends(get_db)) -> Invitation:
    invitation = None
    if token := connection.cookies.get(COOKIE):
        try:
            claims = jwt.decode(
                token, signing_key(), ["HS256"], audience=_AUDIENCE,
                options={"require": ["sub", "exp", "aud"]},
            )  # fmt: skip
            # The cookie names the link, not the friend: a renewed link ends older cookies too.
            invitation = _usable(db, claims["sub"])
        except jwt.InvalidTokenError:
            pass
    if invitation is None:
        raise HTTPException(401, _LINK_ENDED)
    return invitation


class Entry(BaseModel):
    token: str = Field(max_length=100)


class ConsentGiven(BaseModel):
    version: str


class PauseChange(BaseModel):
    paused: bool


class State(BaseModel):
    name: str
    inviter: str
    agreed: bool
    statement: str
    statement_version: str
    status: str
    paused: bool
    known: bool
    """The app has heard enough here to recognise them in a meeting."""
    in_meeting: bool
    """The inviter is learning from a meeting right now, and this friend's speech is kept."""
    speech_seconds: float
    needed_seconds: float


@app.post("/api/session", status_code=204)
def enter(body: Entry, response: Response, db: Session = Depends(get_db)) -> None:
    invitation = _usable(db, hash_token(body.token))
    if invitation is None:
        raise HTTPException(401, _LINK_ENDED)
    days = 90
    claims = {
        "sub": invitation.token_hash,
        "aud": _AUDIENCE,
        "exp": datetime.now(UTC) + timedelta(days=days),
    }
    response.set_cookie(
        COOKIE, jwt.encode(claims, signing_key(), "HS256"), max_age=days * 86400,
        httponly=True, samesite="strict",
        secure=(get_settings().public_address or "").startswith("https:"),
    )  # fmt: skip


@app.get("/api/state", response_model=State)
def state(
    invitation: Invitation = Depends(current_invitation),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> State:
    profile, inviter = invitation.guest.profile, invitation.inviter.name
    return State(
        name=invitation.guest.name,
        inviter=inviter,
        agreed=has_consent(db, invitation.guest_id),
        statement=GUEST_CONSENT_TEXT.format(inviter=inviter),
        statement_version=GUEST_CONSENT_VERSION,
        status=profile.profile_status,
        paused=profile.learning_paused,
        known=profile.anchor is not None,
        in_meeting=parts.meetings.listens_for(invitation.guest_id),
        speech_seconds=profile.speech_s,
        needed_seconds=get_settings().training_speech_s,
    )


@app.post("/api/consent", status_code=204)
def consent(
    body: ConsentGiven,
    invitation: Invitation = Depends(current_invitation),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    """Agreeing also allows the one person named in the statement to use the voice."""
    if body.version != GUEST_CONSENT_VERSION:
        raise HTTPException(409, "The statement has changed. Read it again before agreeing.")
    profile_id, member_id = invitation.guest.profile.id, invitation.inviter_id
    shared = select(VoiceGrant.id).where(
        VoiceGrant.profile_id == profile_id, VoiceGrant.member_id == member_id
    )
    if db.scalar(shared) is None:
        db.add(VoiceGrant(profile_id=profile_id, member_id=member_id))
    give_consent(db, invitation.guest, GUEST_CONSENT_VERSION)
    parts.live.refresh_learning(invitation.guest_id)


@app.put("/api/paused", status_code=204)
def pause(
    body: PauseChange,
    invitation: Invitation = Depends(current_invitation),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    invitation.guest.profile.learning_paused = body.paused
    db.commit()
    parts.live.refresh_learning(invitation.guest_id)


@app.delete("/api/me", status_code=204)
def delete(
    response: Response,
    invitation: Invitation = Depends(current_invitation),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    """Permission taken back: the recordings, the voice and the link itself are gone."""
    remove_member(db, parts, invitation.guest)
    response.delete_cookie(COOKIE)


@app.websocket("/api/live")
async def live(socket: WebSocket) -> None:
    known = socket.headers.get("host") in _expected_hosts()
    if not known or not _same_page(socket, required=True):
        await socket.close(4403)
        return
    try:
        with session_factory()() as db:
            invitation = current_invitation(socket, db)
            guest_id, agreed = invitation.guest_id, has_consent(db, invitation.guest_id)
    except HTTPException:
        await socket.close(4401)
        return
    if not agreed:
        await socket.close(4403)
        return
    await serve(socket, guest_id, guest=True)


@app.get("/", include_in_schema=False)
def page() -> FileResponse:
    return FileResponse(PAGE_DIR / "guest.html", headers={"Cache-Control": "no-cache"})


@app.get("/icon.svg", include_in_schema=False)
def icon() -> FileResponse:
    return FileResponse(PAGE_DIR / "icon.svg")


if PAGE_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=PAGE_DIR / "assets"))


@contextmanager
def listening(settings: Settings, parts: Services) -> Iterator[None]:
    """Runs beside the main server, in the same process, and only when links are turned on."""
    if settings.public_address is None:
        yield
        return
    app.state.services = parts
    # Always on this computer only: the tunnel that people come through runs here as well.
    server = uvicorn.Server(
        uvicorn.Config(app, "127.0.0.1", settings.guest_port, ws_max_size=65536, log_config=None)
    )
    thread = threading.Thread(target=server.run, daemon=True, name="private-links")
    thread.start()
    logger.info("Private links are on: %s", settings.public_address)
    try:
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)
