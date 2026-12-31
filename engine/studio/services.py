"""The long-lived parts of the engine, created once when it starts."""

from dataclasses import dataclass

from fastapi.requests import HTTPConnection

from studio.config import Settings, get_settings
from studio.live import LiveManager
from studio.meetings import MeetingManager
from studio.storage import Storage, get_storage
from studio.training import TrainingManager


@dataclass(frozen=True)
class Services:
    settings: Settings
    storage: Storage
    live: LiveManager
    meetings: MeetingManager
    training: TrainingManager


def build_services() -> Services:
    settings, storage = get_settings(), get_storage()
    live = LiveManager(settings, storage)
    meetings = MeetingManager(settings, storage, live)
    training = TrainingManager(settings, storage, live, meetings)
    return Services(settings, storage, live, meetings, training)


def services(connection: HTTPConnection) -> Services:
    return connection.app.state.services
