"""The rules for voice profiles: consent, who may use a voice, and deletion."""

import uuid
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from studio.models import (
    Consent,
    Member,
    ProfileStatus,
    VoiceClip,
    VoiceGrant,
    VoiceProfile,
    now,
)
from studio.storage import Storage
from studio.voice.learner import Clip
from studio.voice.speech import encode

CONSENT_VERSION = "2026-12-31"
CONSENT_TEXT = (
    "I agree that while I am signed in and my microphone is on in this app, it may keep "
    "recordings of my own voice and learn from them, so that members I choose can speak with an "
    "AI version of my voice. My recordings and voice stay on this computer. The app shows when "
    "it is learning, and I can pause it, or delete my recordings and voice, at any time. This is "
    "my own voice."
)
GUEST_CONSENT_VERSION = "2026-12-31-guest"
GUEST_CONSENT_TEXT = (
    "I agree that while my microphone is on in this page, recordings of my own voice are sent to "
    "{inviter}'s computer and kept there to learn my voice, so that {inviter} can speak with an AI "
    "version of it. The recordings are deleted once my voice is built. I can stop at any time, and "
    "delete my recordings and voice with this link. This is my own voice."
)


class NotAllowedError(Exception):
    pass


def has_consent(db: Session, member_id: uuid.UUID) -> bool:
    return db.scalar(_active_consent(member_id).with_only_columns(Consent.id).limit(1)) is not None


def _active_consent(member_id: uuid.UUID) -> Any:
    return select(Consent).where(
        Consent.member_id == member_id,
        Consent.withdrawn_at.is_(None),
        Consent.statement_version.in_([CONSENT_VERSION, GUEST_CONSENT_VERSION]),
    )


def give_consent(db: Session, member: Member, version: str = CONSENT_VERSION) -> None:
    if not has_consent(db, member.id):
        db.add(Consent(member_id=member.id, statement_version=version))
    member.profile.learning_paused = False
    if member.profile.profile_status == ProfileStatus.OFF:
        member.profile.profile_status = ProfileStatus.LEARNING
    db.commit()


def delete_voice(db: Session, storage: Storage, member: Member) -> None:
    """Withdraw consent, and delete the recordings, the trained voice and everyone's access."""
    for consent in db.scalars(
        select(Consent).where(Consent.member_id == member.id, Consent.withdrawn_at.is_(None))
    ):
        consent.withdrawn_at = now()
    profile = member.profile
    keys = [clip.path for clip in profile.clips]
    keys += [
        k for k in (profile.weights_path, profile.index_path, profile.reference_audio_path) if k
    ]
    db.execute(delete(VoiceClip).where(VoiceClip.profile_id == profile.id))
    db.execute(delete(VoiceGrant).where(VoiceGrant.profile_id == profile.id))
    profile.profile_status = ProfileStatus.OFF
    profile.weights_path = profile.index_path = profile.reference_audio_path = None
    profile.anchor = profile.pitch_hz = profile.error = profile.trained_speech_s = None
    profile.speech_s = profile.train_progress = 0.0
    member.pitch_hz = None
    db.commit()
    for key in keys:
        storage.delete(key)


def usable_profiles(db: Session, member: Member) -> list[VoiceProfile]:
    """Trained voices this member may speak with: their own, and those they were allowed."""
    allowed = select(VoiceGrant.profile_id).where(VoiceGrant.member_id == member.id)
    return list(
        db.scalars(
            select(VoiceProfile)
            .join(Member)
            .where(
                VoiceProfile.weights_path.is_not(None),
                (VoiceProfile.member_id == member.id) | VoiceProfile.id.in_(allowed),
            )
            .order_by(Member.name)
        )
    )


def usable_profile(db: Session, member: Member, profile_id: uuid.UUID) -> VoiceProfile:
    """The check that guards every use of a voice."""
    profile = next((p for p in usable_profiles(db, member) if p.id == profile_id), None)
    if profile is None or not has_consent(db, profile.member_id):
        raise NotAllowedError("You are not allowed to use this voice, or it is not ready yet.")
    return profile


def save_clips(
    db: Session,
    storage: Storage,
    member_id: uuid.UUID,
    clips: list[Clip],
    anchor: np.ndarray,
    max_speech_s: float,
) -> float:
    """Add clips to the member's own profile. Consent is checked again at the moment of saving."""
    profile = db.scalar(select(VoiceProfile).where(VoiceProfile.member_id == member_id))
    if profile is None or profile.learning_paused or not has_consent(db, member_id):
        raise NotAllowedError("Learning is off")
    profile.anchor = anchor.astype("<f4").tobytes()
    for clip in clips:
        if profile.speech_s >= max_speech_s:
            break
        clip_id = uuid.uuid4()
        key = f"clips/{clip_id}.flac"
        storage.put(key, encode(clip.audio, clip.sample_rate))
        db.add(VoiceClip(id=clip_id, profile_id=profile.id, path=key, seconds=clip.seconds))
        profile.speech_s += clip.seconds
        if profile.reference_audio_path is None and clip.seconds >= 5:
            reference = f"references/{profile.id}.flac"
            storage.put(reference, encode(clip.audio, clip.sample_rate))
            profile.reference_audio_path = reference
    db.commit()
    return profile.speech_s
