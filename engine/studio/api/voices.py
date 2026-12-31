"""Your own voice (consent, learning, sharing, deletion) and the voices you may use."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from studio.api.members import remove_voice
from studio.db import get_db
from studio.models import Invitation, Member, ProfileStatus, VoiceGrant, VoiceProfile
from studio.profiles import (
    CONSENT_TEXT,
    CONSENT_VERSION,
    NotAllowedError,
    give_consent,
    has_consent,
    usable_profile,
    usable_profiles,
)
from studio.security import current_member
from studio.services import Services, services

router = APIRouter()


class ConsentStatement(BaseModel):
    version: str
    text: str


class ConsentGiven(BaseModel):
    version: str


class MyVoice(BaseModel):
    profile_id: uuid.UUID
    status: str
    consent: bool
    paused: bool
    speech_seconds: float
    needed_seconds: float
    training_progress: float
    waiting_for: str | None
    error: str | None
    shared_with: list[uuid.UUID]


class PauseChange(BaseModel):
    paused: bool


class UsableVoice(BaseModel):
    profile_id: uuid.UUID
    member_name: str
    mine: bool
    model: str
    has_reference: bool
    licence: str | None


@router.get("/consent", response_model=ConsentStatement)
def statement() -> ConsentStatement:
    return ConsentStatement(version=CONSENT_VERSION, text=CONSENT_TEXT)


@router.get("/my-voice", response_model=MyVoice)
def my_voice(
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> MyVoice:
    profile, needed = member.profile, parts.settings.training_speech_s
    enough = profile.weights_path is None and profile.speech_s >= needed
    return MyVoice(
        profile_id=profile.id,
        status=profile.profile_status,
        consent=has_consent(db, member.id),
        paused=profile.learning_paused,
        speech_seconds=profile.speech_s,
        needed_seconds=needed,
        training_progress=profile.train_progress,
        waiting_for=parts.training.waiting_for() if enough else None,
        error=profile.error,
        shared_with=list(
            db.scalars(select(VoiceGrant.member_id).where(VoiceGrant.profile_id == profile.id))
        ),
    )


@router.post("/my-voice/consent", status_code=204)
def consent(
    body: ConsentGiven,
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    if body.version != CONSENT_VERSION:
        raise HTTPException(409, "The statement has changed. Read it again before agreeing.")
    give_consent(db, member)
    parts.live.refresh_learning(member.id)


@router.put("/my-voice/paused", status_code=204)
def pause(
    body: PauseChange,
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    member.profile.learning_paused = body.paused
    db.commit()
    parts.live.refresh_learning(member.id)


@router.post("/my-voice/retry", status_code=204)
def retry(
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    if member.profile.profile_status != ProfileStatus.FAILED:
        raise HTTPException(409, "There is nothing to try again.")
    member.profile.profile_status, member.profile.error = ProfileStatus.LEARNING, None
    db.commit()
    parts.training.wake()


@router.delete("/my-voice", status_code=204)
def delete(
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    remove_voice(db, parts, member)


@router.put("/my-voice/shared-with/{member_id}", status_code=204)
def share(
    member_id: uuid.UUID, member: Member = Depends(current_member), db: Session = Depends(get_db)
) -> None:
    if not has_consent(db, member.id):
        raise HTTPException(409, "Turn on voice learning before sharing your voice.")
    guest = db.scalar(select(Invitation.id).where(Invitation.guest_id == member_id))
    if member_id == member.id or guest or db.get(Member, member_id) is None:
        raise HTTPException(404, "There is no such member.")
    profile_id = member.profile.id
    exists = select(VoiceGrant).where(
        VoiceGrant.profile_id == profile_id, VoiceGrant.member_id == member_id
    )
    if db.scalar(exists) is None:
        db.add(VoiceGrant(profile_id=profile_id, member_id=member_id))
        db.commit()


@router.delete("/my-voice/shared-with/{member_id}", status_code=204)
def unshare(
    member_id: uuid.UUID,
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> None:
    grant = db.scalar(
        select(VoiceGrant).where(
            VoiceGrant.profile_id == member.profile.id, VoiceGrant.member_id == member_id
        )
    )
    if grant is not None:
        db.delete(grant)
        db.commit()
    parts.live.stop_using(member.profile.id, member_id)


@router.get("/voices", response_model=list[UsableVoice])
def voices(
    member: Member = Depends(current_member), db: Session = Depends(get_db)
) -> list[UsableVoice]:
    return [
        UsableVoice(
            profile_id=p.id,
            member_name=p.member.name,
            mine=p.member_id == member.id,
            model=f"{p.model_name} {p.model_version}",
            has_reference=p.reference_audio_path is not None,
            licence=p.licence,
        )
        for p in usable_profiles(db, member)
    ]


@router.get("/voices/{profile_id}/reference")
def reference(
    profile_id: uuid.UUID,
    member: Member = Depends(current_member),
    db: Session = Depends(get_db),
    parts: Services = Depends(services),
) -> Response:
    """A few seconds of the real voice, to compare with. Only for members who may use it."""
    try:
        profile: VoiceProfile = usable_profile(db, member, profile_id)
    except NotAllowedError as exc:
        raise HTTPException(404, str(exc)) from None
    if profile.reference_audio_path is None:
        raise HTTPException(404, "This voice has no reference clip.")
    return Response(
        parts.storage.get(profile.reference_audio_path),
        media_type="audio/flac",
        headers={"Cache-Control": "no-store"},
    )
