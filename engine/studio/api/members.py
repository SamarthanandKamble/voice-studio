"""Creating a member, signing in, and editing or deleting your own account."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.requests import HTTPConnection
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from studio.config import get_settings
from studio.db import get_db
from studio.models import Invitation, Member, VoiceProfile
from studio.profiles import delete_voice
from studio.security import (
    COOKIE,
    check_attempts,
    create_token,
    current_member,
    hash_password,
    record_failure,
    verify_password,
)
from studio.services import Services, services

router = APIRouter()


class Credentials(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(max_length=200)

    @field_validator("name")
    @classmethod
    def _trim(cls, value: str) -> str:
        if not (value := " ".join(value.split())):
            raise ValueError("Enter a name")
        return value


class NewMember(Credentials):
    password: str = Field(min_length=8, max_length=200)
    email: str | None = Field(default=None, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")


class MemberEdit(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    email: str | None = Field(default=None, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")


class MemberOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    created_at: datetime


class OtherMember(BaseModel):
    id: uuid.UUID
    name: str
    voice_status: str


def _sign_in(connection: HTTPConnection, response: Response, member: Member) -> Member:
    response.set_cookie(
        COOKIE, create_token(member.id), max_age=get_settings().session_hours * 3600,
        httponly=True, samesite="strict", secure=connection.url.scheme == "https",
    )  # fmt: skip
    return member


@router.post("/members", status_code=201, response_model=MemberOut)
def register(
    body: NewMember, connection: HTTPConnection, response: Response, db: Session = Depends(get_db)
) -> Member:
    member = Member(name=body.name, email=body.email, password_hash=hash_password(body.password))
    member.profile = VoiceProfile()
    db.add(member)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Someone already uses this name.") from None
    return _sign_in(connection, response, member)


@router.post("/session", response_model=MemberOut)
def sign_in(
    body: Credentials, connection: HTTPConnection, response: Response, db: Session = Depends(get_db)
) -> Member:
    check_attempts(body.name)
    member = db.scalar(select(Member).where(func.lower(Member.name) == body.name.lower()))
    if not verify_password(body.password, member.password_hash if member else None):
        record_failure(body.name)
        raise HTTPException(401, "The name or password is not right.")
    assert member is not None
    return _sign_in(connection, response, member)


@router.delete("/session", status_code=204)
def sign_out(response: Response) -> None:
    response.delete_cookie(COOKIE)


@router.get("/me", response_model=MemberOut)
def me(member: Member = Depends(current_member)) -> Member:
    return member


@router.patch("/me", response_model=MemberOut)
def edit(
    body: MemberEdit, member: Member = Depends(current_member), db: Session = Depends(get_db)
) -> Member:
    for name, value in body.model_dump(exclude_unset=True).items():
        if name == "name":
            value = " ".join((value or "").split())
            if not value:
                raise HTTPException(422, "Enter a name")
        setattr(member, name, value)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Someone already uses this name.") from None
    return member


@router.delete("/me", status_code=204)
def delete_account(
    response: Response,
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    for guest in db.scalars(
        select(Member)
        .join(Invitation, Invitation.guest_id == Member.id)
        .where(Invitation.inviter_id == member.id)
    ).all():
        remove_member(db, parts, guest)
    remove_member(db, parts, member)
    response.delete_cookie(COOKIE)


@router.get("/members", response_model=list[OtherMember])
def others(
    member: Member = Depends(current_member), db: Session = Depends(get_db)
) -> list[OtherMember]:
    """Names only, so a member can choose whom to share their voice with. Guests cannot use one."""
    guests = select(Invitation.guest_id)
    rows = db.scalars(
        select(Member)
        .join(VoiceProfile)
        .where(
            Member.id != member.id,
            Member.id.not_in(guests),
            VoiceProfile.licence.is_(None),  # not a person here
        )
        .order_by(Member.name)
    )
    return [OtherMember(id=m.id, name=m.name, voice_status=m.profile.profile_status) for m in rows]


def remove_member(db: Session, parts: Services, member: Member) -> None:
    remove_voice(db, parts, member)
    parts.live.close_for(member.id)
    parts.meetings.close_for(member.id)
    db.delete(member)
    db.commit()


def remove_voice(db: Session, parts: Services, member: Member) -> None:
    """Delete, stop everything that was still using the voice, then clear what that left."""
    profile_id = member.profile.id
    delete_voice(db, parts.storage, member)
    parts.live.refresh_learning(member.id)
    parts.live.stop_using(profile_id)
    parts.training.forget(profile_id)
    db.expire_all()
    delete_voice(db, parts.storage, member)
