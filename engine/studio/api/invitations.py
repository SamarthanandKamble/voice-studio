"""Private links for friends who are away: making, renewing and withdrawing them."""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from studio.api.members import remove_member
from studio.config import get_settings
from studio.db import get_db
from studio.models import Invitation, Member, VoiceProfile, now
from studio.profiles import has_consent
from studio.security import current_member
from studio.services import Services, services

router = APIRouter()
_MAX_INVITATIONS = 20


class NewInvitation(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def _trim(cls, value: str) -> str:
        if not (value := " ".join(value.split())):
            raise ValueError("Enter a name")
        return value


class InvitationOut(BaseModel):
    id: uuid.UUID
    name: str
    agreed: bool
    known: bool
    """They said a few words, so the app can recognise them in a meeting."""
    paused: bool
    training_progress: float
    expired: bool
    expires_at: datetime
    voice_status: str
    speech_seconds: float
    needed_seconds: float


class Invitations(BaseModel):
    enabled: bool
    items: list[InvitationOut]


class Link(BaseModel):
    link: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _renew(invitation: Invitation) -> str:
    """A fresh link; the one before it stops working. It cannot be shown again later."""
    settings, token = get_settings(), secrets.token_urlsafe(32)
    invitation.token_hash = hash_token(token)
    invitation.expires_at = now() + timedelta(days=settings.invitation_days)
    # After the #, so that it is never part of a request or in anyone's log.
    return f"{settings.public_address}/#{token}"


def _require_enabled() -> None:
    if get_settings().public_address is None:
        raise HTTPException(409, "Private links are not turned on for this computer.")


def _own(invitation_id: uuid.UUID, member: Member, db: Session) -> Invitation:
    invitation = db.get(Invitation, invitation_id)
    if invitation is None or invitation.inviter_id != member.id:
        raise HTTPException(404, "There is no such invitation.")
    return invitation


@router.get("/invitations", response_model=Invitations)
def listed(member: Member = Depends(current_member), db: Session = Depends(get_db)) -> Invitations:
    settings, items = get_settings(), []
    for i in db.scalars(
        select(Invitation).where(Invitation.inviter_id == member.id).order_by(Invitation.created_at)
    ):
        agreed = has_consent(db, i.guest_id)
        items.append(
            InvitationOut(
                id=i.id,
                name=i.guest.name,
                agreed=agreed,
                known=i.guest.profile.anchor is not None,
                paused=i.guest.profile.learning_paused,
                training_progress=i.guest.profile.train_progress,
                expired=not agreed and i.expires_at <= now(),
                expires_at=i.expires_at,
                voice_status=i.guest.profile.profile_status,
                speech_seconds=i.guest.profile.speech_s,
                needed_seconds=settings.training_speech_s,
            )
        )
    return Invitations(enabled=settings.public_address is not None, items=items)


@router.post("/invitations", status_code=201, response_model=Link)
def invite(
    body: NewInvitation, member: Member = Depends(current_member), db: Session = Depends(get_db)
) -> Link:
    _require_enabled()
    mine = select(Invitation.id).where(Invitation.inviter_id == member.id)
    if len(db.scalars(mine).all()) >= _MAX_INVITATIONS:
        raise HTTPException(409, "Remove an old invitation first.")
    # No password matches an empty hash, so a guest can never sign in to the app itself.
    guest = Member(name=body.name, password_hash="", profile=VoiceProfile())
    invitation = Invitation(inviter=member, guest=guest)
    link = _renew(invitation)
    db.add(invitation)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Someone already uses this name.") from None
    return Link(link=link)


@router.post("/invitations/{invitation_id}/link", response_model=Link)
def new_link(
    invitation_id: uuid.UUID,
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> Link:
    _require_enabled()
    invitation = _own(invitation_id, member, db)
    link = _renew(invitation)
    db.commit()
    parts.live.close_for(invitation.guest_id)
    return Link(link=link)


@router.delete("/invitations/{invitation_id}", status_code=204)
def withdraw(
    invitation_id: uuid.UUID,
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    """Also deletes what the friend recorded, and their voice."""
    remove_member(db, parts, _own(invitation_id, member, db).guest)
