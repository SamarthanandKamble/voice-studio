import numpy as np
import pytest

from studio.voice.chunks import BadFrameError, BlockBuffer, MicFrame, read_frame, write_frame


def frame(sequence: int, value: float = 0.5, size: int = 480) -> MicFrame:
    return MicFrame(sequence, sequence * 10, np.full(size, value, dtype=np.float32))


def test_frames_survive_the_wire():
    data = write_frame(7, 1234, 5.5, False, np.array([0.0, 0.5, -1.0], dtype=np.float32))
    assert int.from_bytes(data[:4], "little") == 7
    audio = np.frombuffer(data[16:], "<i2")
    assert audio.tolist() == [0, 16383, -32767]


@pytest.mark.parametrize("data", [b"", b"12345678", b"123456789", bytes(70_000)])
def test_malformed_frames_are_refused(data):
    with pytest.raises(BadFrameError):
        read_frame(data)


def test_blocks_come_out_in_order_with_their_capture_time():
    buffer = BlockBuffer(960, 48_000)
    buffer.push(frame(0, 0.1), 48_000)
    assert buffer.pop() is None
    buffer.push(frame(1, 0.2), 48_000)
    audio, captured = buffer.pop()
    assert audio.shape == (960,) and audio[0] == pytest.approx(0.1)
    assert captured == 0


def test_a_short_gap_becomes_silence_and_late_frames_are_dropped():
    buffer = BlockBuffer(480 * 4, 48_000)
    for sequence in (0, 3, 1):
        buffer.push(frame(sequence), 48_000)
    audio, _ = buffer.pop()
    assert audio[0] == 0.5 and not audio[480:1440].any() and audio[1440] == 0.5
    assert buffer.dropped == 3  # two missing, one late


def test_falling_behind_skips_the_oldest_audio():
    buffer = BlockBuffer(480, 960)
    for sequence in range(20):
        buffer.push(frame(sequence, sequence / 20), 48_000)
    assert buffer.waiting <= 480 + 960
    audio, _ = buffer.pop()
    assert audio[0] > 0.5
    assert buffer.dropped > 0
