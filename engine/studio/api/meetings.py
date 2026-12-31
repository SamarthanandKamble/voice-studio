"""The connection a page uses to let the app learn friends' voices from a meeting.

From the page:  start {sample_rate}, then the meeting's sound (frames as in voice/chunks.py), stop
To the page:    friends [...], heard {friend, seconds, speech_seconds}, ignored {total_seconds},
                error {message}, ended
"""

import asyncio
import json
from typing import Any, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from studio.db import session_factory
from studio.live import BusyError
from studio.meetings import Meeting
from studio.security import current_member, origin_allowed
from studio.services import services
from studio.voice.chunks import BadFrameError, read_frame

router = APIRouter()


class Start(BaseModel):
    type: Literal["start"]
    sample_rate: Literal[16000, 32000, 44100, 48000, 96000]


@router.websocket("/meeting")
async def meeting(socket: WebSocket) -> None:
    if not origin_allowed(socket):
        await socket.close(4403)
        return
    try:
        with session_factory()() as db:
            member_id = current_member(socket, db).id
    except Exception:
        await socket.close(4401)
        return
    await socket.accept()

    manager, loop = services(socket).meetings, asyncio.get_running_loop()
    outgoing: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def send(message: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(outgoing.put_nowait, message)

    async def write() -> None:
        while (message := await outgoing.get())["type"] != "ended":
            await socket.send_text(json.dumps(message, default=str))
        await socket.close(1000)

    async def read(meeting: Meeting) -> None:
        while True:
            message = await socket.receive()
            if message["type"] == "websocket.disconnect" or message.get("bytes") is None:
                return
            manager.push(meeting, read_frame(message["bytes"]).audio)

    open_meeting: Meeting | None = None
    try:
        start = Start.model_validate_json(await socket.receive_text())
        open_meeting = await run_in_threadpool(manager.open, member_id, start.sample_rate, send)
        tasks = [asyncio.create_task(write()), asyncio.create_task(read(open_meeting))]
        done, waiting = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in waiting:
            task.cancel()
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    except BusyError as exc:
        await _refuse(socket, str(exc), 4409)
    except (ValidationError, BadFrameError, KeyError):
        await _refuse(socket, "The page sent something the engine does not understand.", 4400)
    finally:
        if open_meeting is not None:
            manager.close(open_meeting)  # quick, and must also happen when this is cancelled


async def _refuse(socket: WebSocket, message: str, code: int) -> None:
    await socket.send_text(json.dumps({"type": "error", "message": message}))
    await socket.close(code)
