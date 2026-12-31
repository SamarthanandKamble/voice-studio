"""The voice code with its real models. Uses openly licensed FLEURS clips (CC-BY-4.0)."""

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
import soxr

from studio.config import get_settings
from studio.voice.converter import LiveSettings, StreamConverter
from studio.voice.learner import LearnerSettings, Verdict, VoiceLearner
from studio.voice.speech import SpeakerEmbedder, SpeechSegmenter

RATE = 48_000
CLIPS = Path(__file__).parent / "clips"
settings = get_settings()
pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (settings.speech_model_dir / "silero_vad.onnx").is_file(), reason="models missing"
    ),
]


def speech(name: str) -> np.ndarray:
    audio, rate = sf.read(CLIPS / f"{name}.flac", dtype="float32")
    return soxr.resample(audio, rate, RATE)


def quiet(seconds: float) -> np.ndarray:
    return np.random.default_rng(0).normal(0, 1e-4, int(RATE * seconds)).astype(np.float32)


@pytest.fixture(scope="module")
def embedder() -> SpeakerEmbedder:
    return SpeakerEmbedder(settings.speech_model_dir / "wespeaker_en_voxceleb_resnet34_LM.onnx")


def listen(embedder: SpeakerEmbedder, names: list[str], anchor=None, gain: float = 1.0):
    limits = LearnerSettings()
    vad = SpeechSegmenter(settings.speech_model_dir / "silero_vad.onnx", limits.max_segment_s)
    learner = VoiceLearner(vad, embedder, RATE, limits, anchor)
    heard = []
    for name in names:
        audio = np.concatenate([speech(name) * gain, quiet(1.5)])
        for start in range(0, audio.size, 960):
            heard += [(name, h) for h in learner.push(audio[start : start + 960])]
    return learner, heard


def test_it_keeps_the_members_speech_and_drops_everyone_else(embedder):
    learner, heard = listen(embedder, ["hi_male", "hi_male", "hi_female", "mr_female", "en_male"])
    assert learner.anchor is not None
    kept = [(name, h) for name, h in heard if h.clips]
    assert {name for name, _ in kept} == {"hi_male"}
    assert sum(c.seconds for _, h in kept for c in h.clips) >= 10
    others = [h.verdict for name, h in heard if name != "hi_male"]
    assert others and all(v in (Verdict.ANOTHER_VOICE, Verdict.TOO_SHORT) for v in others)


def test_kept_clips_hold_the_sound_that_was_heard(embedder):
    _, heard = listen(embedder, ["hi_male", "hi_male"])
    for clip in (c for _, h in heard for c in h.clips):
        native = soxr.resample(clip.audio, RATE, 16_000)
        size = min(native.size, clip.speech.size)
        assert np.corrcoef(native[:size], clip.speech[:size])[0, 1] > 0.95


def test_two_people_talking_at_the_start_do_not_become_one_voice(embedder):
    learner, heard = listen(embedder, ["hi_male", "hi_female", "hi_male"])
    assert learner.anchor is None
    assert Verdict.INCONSISTENT in [h.verdict for _, h in heard]
    assert not any(h.clips for _, h in heard)


def test_very_quiet_speech_is_not_learned(embedder):
    _, heard = listen(embedder, ["hi_male"], gain=0.02)
    assert not any(h.clips or h.verdict == Verdict.KEPT for _, h in heard)


# -- conversion --------------------------------------------------------------------------------


def base_voice(rvc_dir: Path) -> bytes:
    """RVC's own pretrained speaker, packed as a voice file. A real voice, but nobody's here."""
    import io

    import torch

    saved = torch.load(
        rvc_dir / "assets" / "pretrained_v2" / "f0G40k.pth", map_location="cpu", weights_only=True
    )
    weight = {k: v.half() for k, v in saved["model"].items() if "enc_q" not in k}
    resblocks = [[1, 3, 5], [1, 3, 5], [1, 3, 5]]
    config = [1025, 32, 192, 192, 768, 2, 6, 3, 0, "1", [3, 7, 11], resblocks,
              [10, 10, 2, 2], 512, [16, 16, 4, 4], 109, 256, 40_000]  # fmt: skip
    buffer = io.BytesIO()
    torch.save({"weight": weight, "config": config, "version": "v2", "f0": 1}, buffer)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def runtime():
    from studio.voice.rvc import RvcRuntime

    if not (settings.rvc_dir / "assets" / "pretrained_v2" / "f0G40k.pth").is_file():
        pytest.skip("RVC is not installed")
    return RvcRuntime(settings.rvc_dir, "cpu")


@pytest.fixture(scope="module")
def voice(runtime):
    return runtime.load_voice("base", base_voice(settings.rvc_dir), None, 200.0)


def convert(converter: StreamConverter, audio: np.ndarray):
    blocks = range(0, audio.size - converter.block + 1, converter.block)
    return [converter.process(audio[start : start + converter.block]) for start in blocks]


def test_speech_comes_out_in_the_target_pitch(runtime, voice):
    converter = StreamConverter(runtime, voice, RATE, LiveSettings(block_ms=400))
    source = speech("hi_male")[: RATE * 6]
    results = convert(converter, source)
    out = np.concatenate([r.audio for r in results])
    assert all(r.audio.size == converter.block for r in results)
    assert not results[-1].silent
    assert 100 < converter.source_pitch_hz < 160
    heard = np.median(runtime.voiced_pitch(soxr.resample(out, RATE, 16_000)))
    assert heard == pytest.approx(200, rel=0.15)


def test_silence_stays_silent(runtime, voice):
    converter = StreamConverter(runtime, voice, RATE, LiveSettings(block_ms=400), 130.0)
    results = convert(converter, quiet(2))
    assert results[-1].silent and not results[-1].audio.any()


def test_switching_voices_mid_speech_keeps_the_sound_continuous(runtime, voice):
    converter = StreamConverter(runtime, voice, RATE, LiveSettings(block_ms=400), 130.0)
    source = speech("hi_male")
    before = convert(converter, source[: converter.block * 5])
    converter.set_voice(runtime.load_voice("other", base_voice(settings.rvc_dir), None, 120.0))
    after = convert(converter, source[converter.block * 5 : converter.block * 8])
    assert not after[0].silent
    joined = np.concatenate([before[-1].audio[-480:], after[0].audio[:480]])
    step = np.abs(np.diff(joined))
    assert step[479] <= step.max() * 1.01 and step[479] < 0.2


def test_two_sessions_do_not_hear_each_other(runtime, voice):
    options = LiveSettings(block_ms=400)
    mixed, alone = (StreamConverter(runtime, voice, RATE, options, 130.0) for _ in range(2))
    noise = StreamConverter(runtime, voice, RATE, options, 220.0)
    ours, theirs = speech("hi_male"), speech("hi_female")
    for start in range(0, mixed.block * 4, mixed.block):
        piece = slice(start, start + mixed.block)
        noise.process(theirs[piece])
        # The network adds a little randomness, so compare the state that feeds it.
        mixed.process(ours[piece])
        alone.process(ours[piece])
    assert np.array_equal(mixed._input_16k.numpy(), alone._input_16k.numpy())
    assert np.array_equal(mixed._rvc.cache_pitchf.numpy(), alone._rvc.cache_pitchf.numpy())


def test_a_tampered_voice_file_cannot_run_code(runtime):
    import io
    import pickle

    import torch

    class Attack:
        def __reduce__(self):
            return (print, ("code ran",))

    buffer = io.BytesIO()
    torch.save({"weight": Attack()}, buffer)
    with pytest.raises(pickle.UnpicklingError):
        runtime.load_voice("bad", buffer.getvalue(), None, 100.0)
