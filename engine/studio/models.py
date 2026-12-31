"""Database tables. Only metadata lives here: audio and voices are encrypted files."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator[datetime]):
    """SQLite forgets time zones, so everything is stored and returned as UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value: datetime | None, dialect: object) -> datetime | None:
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UtcDateTime()}


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


class ProfileStatus(StrEnum):
    OFF = "off"  # no consent, nothing is collected
    LEARNING = "learning"  # collecting speech
    TRAINING = "training"
    READY = "ready"
    FAILED = "failed"


class Member(Base):
    __tablename__ = "members"
    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(String(100), unique=True)
    email: Mapped[str | None] = mapped_column(String(320))
    password_hash: Mapped[str] = mapped_column(String(200))
    pitch_hz: Mapped[float | None]
    """This member's usual pitch when speaking, so later sessions start at once."""
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)

    profile: Mapped["VoiceProfile"] = relationship(
        back_populates="member", cascade="all, delete-orphan", passive_deletes=True
    )


class VoiceProfile(Base):
    __tablename__ = "voice_profiles"
    id: Mapped[uuid.UUID] = _id()
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), unique=True
    )
    profile_status: Mapped[str] = mapped_column(String(20), default=ProfileStatus.OFF)
    learning_paused: Mapped[bool] = mapped_column(default=False)
    model_name: Mapped[str] = mapped_column(String(50), default="rvc")
    model_version: Mapped[str] = mapped_column(String(50), default="v2-40k")
    reference_audio_path: Mapped[str | None] = mapped_column(String(200))
    """Storage key of a short clip of the real voice, for comparing."""
    weights_path: Mapped[str | None] = mapped_column(String(200))
    index_path: Mapped[str | None] = mapped_column(String(200))
    pitch_hz: Mapped[float | None]
    anchor: Mapped[bytes | None] = mapped_column(LargeBinary)
    """Speaker embedding used to keep other people's speech out of this profile."""
    licence: Mapped[str | None] = mapped_column(String(300))
    """Only for test voices, made from openly licensed recordings: the licence and whom to credit.
    It stands in for the owner's consent, and lets every member use the voice."""
    speech_s: Mapped[float] = mapped_column(default=0.0)
    trained_speech_s: Mapped[float | None]
    train_progress: Mapped[float] = mapped_column(default=0.0)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)

    member: Mapped[Member] = relationship(back_populates="profile")
    clips: Mapped[list["VoiceClip"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="VoiceClip.created_at"
    )


class VoiceClip(Base):
    """A stretch of the member's own speech, kept until training no longer needs it."""

    __tablename__ = "voice_clips"
    id: Mapped[uuid.UUID] = _id()
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("voice_profiles.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(String(200))
    seconds: Mapped[float]
    created_at: Mapped[datetime] = mapped_column(default=now)


class Consent(Base):
    """A history: withdrawing sets withdrawn_at, and the row stays until the member is deleted."""

    __tablename__ = "consents"
    id: Mapped[uuid.UUID] = _id()
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), index=True
    )
    statement_version: Mapped[str] = mapped_column(String(50))
    granted_at: Mapped[datetime] = mapped_column(default=now)
    withdrawn_at: Mapped[datetime | None]


class VoiceGrant(Base):
    """The owner of a voice allows one other member to speak with it."""

    __tablename__ = "voice_grants"
    __table_args__ = (UniqueConstraint("profile_id", "member_id"),)
    id: Mapped[uuid.UUID] = _id()
    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("voice_profiles.id", ondelete="CASCADE")
    )
    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=now)


class Invitation(Base):
    """A private link for a friend who is away. The friend is a member who cannot sign in."""

    __tablename__ = "invitations"
    id: Mapped[uuid.UUID] = _id()
    inviter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), index=True
    )
    guest_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), unique=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    """Only a hash is kept, so the database does not hold working links."""
    expires_at: Mapped[datetime]
    """The friend has to agree before this. After that the link keeps working, for deletion."""
    created_at: Mapped[datetime] = mapped_column(default=now)

    inviter: Mapped[Member] = relationship(foreign_keys=inviter_id)
    guest: Mapped[Member] = relationship(foreign_keys=guest_id)


class ConversionSession(Base):
    __tablename__ = "conversion_sessions"
    id: Mapped[uuid.UUID] = _id()
    source_member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), index=True
    )
    target_voice_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("voice_profiles.id", ondelete="SET NULL"), index=True
    )
    model_name: Mapped[str] = mapped_column(String(50))
    session_status: Mapped[str] = mapped_column(String(20), default="active")
    started_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]


class ConversionMetric(Base):
    __tablename__ = "conversion_metrics"
    id: Mapped[uuid.UUID] = _id()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversion_sessions.id", ondelete="CASCADE"), index=True
    )
    processing_latency: Mapped[float]
    """Median milliseconds to convert one block."""
    end_to_end_latency: Mapped[float | None]
    """Milliseconds from microphone to speaker, as measured by the page."""
    dropped_chunks: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=now)
