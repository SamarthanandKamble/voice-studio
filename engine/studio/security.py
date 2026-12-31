"""Sign-in: a signed token in an HttpOnly, SameSite=Strict cookie."""

import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException
from fastapi.requests import HTTPConnection
from sqlalchemy.orm import Session

from studio.config import get_settings
from studio.db import get_db
from studio.models import Member
from studio.storage import signing_key

COOKIE = "voice_studio"
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
_hasher = PasswordHasher()
_DUMMY = _hasher.hash("no such member")
_failures: dict[str, list[float]] = {}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored: str | None) -> bool:
    """Takes the same time whether or not the member exists."""
    try:
        return _hasher.verify(stored or _DUMMY, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def check_attempts(name: str) -> None:
    recent = [t for t in _failures.get(name, []) if t > time.monotonic() - 300]
    _failures[name] = recent
    if len(recent) >= 8:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")


def record_failure(name: str) -> None:
    _failures.setdefault(name, []).append(time.monotonic())


def create_token(member_id: uuid.UUID) -> str:
    expires = datetime.now(UTC) + timedelta(hours=get_settings().session_hours)
    return jwt.encode({"sub": str(member_id), "exp": expires}, signing_key(), "HS256")


def current_member(connection: HTTPConnection, db: Session = Depends(get_db)) -> Member:
    member = None
    if token := connection.cookies.get(COOKIE):
        try:
            claims = jwt.decode(
                token, signing_key(), ["HS256"], options={"require": ["sub", "exp"]}
            )
            member = db.get(Member, uuid.UUID(claims["sub"]))
        except (jwt.InvalidTokenError, ValueError):
            pass
    if member is None:
        raise HTTPException(401, "Sign in to continue.")
    return member


def origin_allowed(connection: HTTPConnection) -> bool:
    """Other websites open in the same browser must not reach the engine or the microphone."""
    origin = connection.headers.get("origin")
    if origin is None:
        return True
    host = connection.headers.get("host", "")
    return origin in (f"http://{host}", f"https://{host}", *get_settings().allowed_origins)
