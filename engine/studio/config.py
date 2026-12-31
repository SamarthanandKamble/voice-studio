"""All configuration comes from environment variables (or engine/.env). See .env.example."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from studio.voice.converter import LiveSettings
from studio.voice.learner import LearnerSettings
from studio.voice.meeting import MeetingSettings

ENGINE_DIR = Path(__file__).resolve().parent.parent
PAGE_DIR = ENGINE_DIR.parent / "web" / "dist"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENGINE_DIR / ".env", extra="ignore")

    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: Path = ENGINE_DIR / "data"
    database_url: str | None = None
    """Defaults to an SQLite file in data_dir. PostgreSQL works too."""
    secret_key: str | None = Field(default=None, min_length=32)
    """Signs sign-in cookies. Kept in the system keychain when not set."""
    storage_key: str | None = None
    """32 bytes, base64. Encrypts recordings and voices. Kept in the keychain when not set."""
    session_hours: int = 24 * 7
    allowed_origins: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]
    """Pages that may use the engine, besides its own."""

    public_address: str | None = Field(default=None, pattern=r"^https?://[^/]+$")
    """Where friends reach guest_port from outside, such as https://my-mac.example.ts.net.
    Without it nothing listens for them and no private links can be made."""
    guest_port: int = 8766
    invitation_days: int = 7
    max_guests_live: int = Field(default=2, ge=1)

    rvc_dir: Path = ENGINE_DIR / "vendor" / "rvc"
    speech_model_dir: Path = ENGINE_DIR / "vendor" / "speech"
    device: str = "auto"

    block_ms: int = Field(default=160, ge=100, le=1000)
    crossfade_ms: int = Field(default=50, ge=20, le=100)
    context_ms: int = Field(default=2500, ge=500, le=5000)
    index_rate: float = Field(default=0.5, ge=0, le=1)
    gate_dbfs: float = -55.0
    max_live_sessions: int = Field(default=1, ge=1)
    resume_seconds: float = 15.0
    max_backlog_ms: int = 500

    speaker_similarity_min: float = 0.5
    training_speech_s: float = 600.0
    max_speech_s: float = 1200.0
    train_epochs: int = Field(default=50, ge=1)
    train_batch_size: int = Field(default=8, ge=1)
    train_on_battery: bool = False
    auto_train: bool = True

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.data_dir / 'studio.db').as_posix()}"

    def live(self) -> LiveSettings:
        return LiveSettings(
            block_ms=self.block_ms,
            crossfade_ms=self.crossfade_ms,
            context_ms=self.context_ms,
            index_rate=self.index_rate,
            gate_dbfs=self.gate_dbfs,
        )

    def meeting(self) -> MeetingSettings:
        return MeetingSettings(similarity_min=self.speaker_similarity_min)

    def learner(self) -> LearnerSettings:
        return LearnerSettings(similarity_min=self.speaker_similarity_min)


@lru_cache
def get_settings() -> Settings:
    return Settings()
