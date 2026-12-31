"""Exercise a running engine the way the page does, with recorded speech instead of a microphone.

    python -m scripts.try_live SPEECH.flac OUTPUT.wav [--block-ms 160]

Creates two throwaway members, lets the first learn a voice from the recording, waits for the
training, shares the voice, and has the second member speak with it. Deletes both at the end.
Start the engine with TRAINING_SPEECH_S and TRAIN_EPOCHS set low, or this takes hours.
"""

import argparse
import asyncio
import json
import secrets
import struct
import time
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf
import soxr
import websockets

RATE, CHUNK = 48_000, 960


class Member:
    def __init__(self, address: str) -> None:
        self.address = address
        self.http = httpx.Client(base_url=f"http://{address}/api", timeout=60)
        name = f"Trial {secrets.token_hex(3)}"
        body = {"name": name, "password": secrets.token_urlsafe(12)}
        self.id = self._ok(self.http.post("/members", json=body)).json()["id"]

    @staticmethod
    def _ok(response: httpx.Response) -> httpx.Response:
        response.raise_for_status()
        return response

    def call(self, method: str, path: str, **body: object) -> httpx.Response:
        return self._ok(self.http.request(method, path, json=body or None))

    def connect(self) -> websockets.connect:
        cookie = "; ".join(f"{k}={v}" for k, v in self.http.cookies.items())
        return websockets.connect(
            f"ws://{self.address}/api/live", additional_headers={"Cookie": cookie}
        )


async def talk(member: Member, audio: np.ndarray, voice: str | None, speed: float = 1.0):
    """Send the recording at the pace of a real microphone and collect what comes back."""
    frames, events, delays = [], [], []
    async with member.connect() as socket:
        await socket.send(json.dumps({"type": "start", "sample_rate": RATE}))
        ready = json.loads(await socket.recv())
        assert ready["type"] == "ready", ready
        if voice:
            await socket.send(json.dumps({"type": "target", "profile_id": voice}))
            while (message := json.loads(await socket.recv()))["type"] != "target_ready":
                assert message["type"] != "error", message
        begun = time.monotonic()

        def clock() -> int:
            return int((time.monotonic() - begun) * 1000)

        async def receive() -> None:
            async for message in socket:
                if isinstance(message, str):
                    events.append(json.loads(message))
                    continue
                _, captured, compute, flags = struct.unpack_from("<IIfI", message)
                frames.append((np.frombuffer(message[16:], "<i2") / 32768, compute, flags))
                delays.append(clock() - captured)

        receiver = asyncio.create_task(receive())
        pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
        for number, start in enumerate(range(0, pcm.size - CHUNK + 1, CHUNK)):
            due = begun + number * CHUNK / RATE / speed
            await asyncio.sleep(max(0, due - time.monotonic()))
            header = struct.pack("<II", number, clock())
            await socket.send(header + pcm[start : start + CHUNK].tobytes())
        await asyncio.sleep(1.5)
        await socket.send(json.dumps({"type": "stop"}))
        await receiver
    return frames, events, delays


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("speech", type=Path)
    parser.add_argument("speaker", type=Path, help="another person's speech, to convert")
    parser.add_argument("output", type=Path)
    parser.add_argument("--address", default="127.0.0.1:8765")
    args = parser.parse_args()

    def load(path: Path) -> np.ndarray:
        audio, rate = sf.read(path, dtype="float32")
        return np.concatenate([soxr.resample(audio, rate, RATE), np.zeros(RATE, np.float32)])

    owner, speaker = Member(args.address), Member(args.address)
    try:
        version = owner.call("GET", "/consent").json()["version"]
        owner.call("POST", "/my-voice/consent", version=version)
        needed = owner.call("GET", "/my-voice").json()["needed_seconds"]
        recording = load(args.speech)
        repeats = int(np.ceil(needed * RATE / (recording.size - RATE))) + 1
        _, events, _ = await talk(owner, np.tile(recording, repeats), None, speed=8)
        print("Heard:", [(e["verdict"], e["seconds"]) for e in events if e["type"] == "heard"])
        began = time.monotonic()
        while (state := owner.call("GET", "/my-voice").json())["status"] != "ready":
            assert state["status"] != "failed", state
            assert time.monotonic() - began < 600, state
            await asyncio.sleep(2)
        print(f"Trained in {time.monotonic() - began:.0f} s")

        assert speaker.call("GET", "/voices").json() == []
        owner.call("PUT", f"/my-voice/shared-with/{speaker.id}")
        voice = speaker.call("GET", "/voices").json()[0]["profile_id"]
        frames, events, delays = await talk(speaker, load(args.speaker), voice)
        sf.write(args.output, np.concatenate([f[0] for f in frames]), RATE)
        compute = [f[1] for f in frames if not f[2] & 2]
        print(f"{len(frames)} blocks, compute median {np.median(compute):.0f} ms, "
              f"max {max(compute):.0f} ms, microphone to page "
              f"{np.median(delays):.0f} ms")  # fmt: skip
        print("Last metrics:", [e for e in events if e["type"] == "metrics"][-1])
    finally:
        for member in (owner, speaker):
            member.call("DELETE", "/me")


if __name__ == "__main__":
    asyncio.run(main())
