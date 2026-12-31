"""The live connection. Text messages are JSON; binary messages are audio (see voice/chunks.py).

From the page:  start {sample_rate, resume?}, target {profile_id | null}, latency {ms}, stop
To the page:    ready, target_loading, target_ready, voice_ended, metrics, learning, heard, error
"""

import asyncio
import json
import logging
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

from studio.db import session_factory
from studio.live import BusyError, LiveManager, LiveSession
from studio.profiles import NotAllowedError
from studio.security import current_member, origin_allowed
from studio.services import services
from studio.voice.chunks import BadFrameError, read_frame

logger = logging.getLogger(__name__)
router = APIRouter()
_MAX_QUEUED = 200


class Start(BaseModel):
    type: Literal["start"]
    sample_rate: Literal[16000, 32000, 44100, 48000, 96000]
    resume: uuid.UUID | None = None


class Target(BaseModel):
    type: Literal["target"]
    profile_id: uuid.UUID | None


class Latency(BaseModel):
    type: Literal["latency"]
    ms: float = Field(ge=0, le=60_000)


class Stop(BaseModel):
    type: Literal["stop"]


_message: TypeAdapter[Target | Latency | Stop] = TypeAdapter(
    Annotated[Target | Latency | Stop, Field(discriminator="type")]
)


@router.websocket("/live")
async def live(socket: WebSocket) -> None:
    if not origin_allowed(socket):
        await socket.close(4403)
        return
    try:
        with session_factory()() as db:
            member_id = current_member(socket, db).id
    except Exception:
        await socket.close(4401)
        return
    await serve(socket, member_id)


async def serve(socket: WebSocket, member_id: uuid.UUID, guest: bool = False) -> None:
    await socket.accept()

    manager = services(socket).live
    loop = asyncio.get_running_loop()
    outgoing: asyncio.Queue[bytes | dict[str, Any]] = asyncio.Queue()

    def enqueue(message: bytes | dict[str, Any]) -> None:
        # A page that stopped reading must not fill the memory, so its audio is dropped.
        if isinstance(message, dict) or outgoing.qsize() < _MAX_QUEUED:
            outgoing.put_nowait(message)

    def send(message: bytes | dict[str, Any]) -> None:
        loop.call_soon_threadsafe(enqueue, message)

    async def write() -> None:
        while True:
            message = await outgoing.get()
            if isinstance(message, bytes):
                await socket.send_bytes(message)
            else:
                await socket.send_text(json.dumps(message, default=str))

    writer = asyncio.create_task(write())
    session: LiveSession | None = None
    try:
        start = Start.model_validate_json(await socket.receive_text())
        if start.resume:
            session = manager.resume(start.resume, member_id, send)
            if session and session.sample_rate != start.sample_rate:
                await run_in_threadpool(manager.close, session)
                session = None
        resumed = session is not None
        if session is None:
            session = await run_in_threadpool(
                manager.open, member_id, start.sample_rate, send, guest
            )
        send({"type": "ready", "session_id": session.id, "resumed": resumed,
              "profile_id": session.profile_id,
              "learning": session.learner is not None})  # fmt: skip
        await _receive(socket, manager, session, send)
    except WebSocketDisconnect:
        if session is not None:
            manager.detach(session, send)
            session = None
    except BusyError as exc:
        await _fail(socket, writer, str(exc), 4409)
    except (ValidationError, BadFrameError, KeyError, ValueError):
        await _fail(socket, writer, "The page sent something the engine does not understand.", 4400)
    finally:
        writer.cancel()
        if session is not None:
            await run_in_threadpool(manager.close, session)


async def _receive(
    socket: WebSocket, manager: LiveManager, session: LiveSession, send: Any
) -> None:
    switching: asyncio.Task[None] | None = None
    while not session.closed:
        message = await socket.receive()
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))
        if (data := message.get("bytes")) is not None:
            manager.push(session, read_frame(data))
            continue
        command = _message.validate_json(message["text"])
        if isinstance(command, Stop):
            break
        if isinstance(command, Latency):
            session.page_latency_ms = command.ms
            continue
        if switching is not None:
            await switching  # one switch at a time, in the order they were asked for
        switching = asyncio.create_task(_switch(manager, session, command.profile_id, send))
    if switching is not None:
        await switching
    if socket.client_state.name == "CONNECTED":
        await socket.close(1000)


async def _switch(
    manager: LiveManager, session: LiveSession, profile_id: uuid.UUID | None, send: Any
) -> None:
    """Runs beside the audio, so the old voice keeps going while the new one loads."""
    send({"type": "target_loading", "profile_id": profile_id})
    try:
        await run_in_threadpool(manager.set_target, session, profile_id)
        send({"type": "target_ready", "profile_id": profile_id})
    except NotAllowedError as exc:
        send({"type": "error", "message": str(exc)})
    except Exception:
        logger.exception("Could not load a voice")
        send({"type": "error", "message": "This voice could not be loaded."})


async def _fail(socket: WebSocket, writer: asyncio.Task[None], message: str, code: int) -> None:
    writer.cancel()
    try:
        await socket.send_text(json.dumps({"type": "error", "message": message}))
        await socket.close(code)
    except RuntimeError:
        logger.debug("The page had already gone")
