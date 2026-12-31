"""Add a voice trained elsewhere from openly licensed recordings, to try the app with.

    python -m scripts.add_test_voice "Test voice (Hindi)" VOICE.pth VOICE.index REFERENCE.wav \\
        --pitch 129 --licence "Test voice. IndicVoices-R by AI4Bharat, CC-BY-4.0"

Every member can use it. Never add a real person's voice this way: they join and agree themselves.
Close the app first. Run it again with --remove and the same name to delete the voice.
"""

import argparse
import uuid
from pathlib import Path

import soundfile as sf
from sqlalchemy import select

from studio.config import get_settings
from studio.db import session_factory
from studio.main import migrate
from studio.models import Member, ProfileStatus, VoiceProfile
from studio.profiles import delete_voice
from studio.storage import get_storage
from studio.voice.speech import encode


def add(
    name: str, weights: Path, index: Path, reference: Path, pitch: float, licence: str
) -> uuid.UUID:
    storage, profile_id = get_storage(), uuid.uuid4()
    audio, rate = sf.read(reference, dtype="float32", always_2d=True)
    with session_factory()() as db:
        # No password matches an empty hash, so nobody can sign in as a test voice.
        member = Member(name=name, password_hash="")
        profile = VoiceProfile(
            id=profile_id,
            weights_path=f"voices/{profile_id}.pth",
            index_path=f"voices/{profile_id}.index",
            reference_audio_path=f"references/{profile_id}.flac",
            profile_status=ProfileStatus.READY,
            pitch_hz=pitch,
            licence=licence,
        )
        member.profile = profile
        storage.put(f"voices/{profile_id}.pth", weights.read_bytes())
        storage.put(f"voices/{profile_id}.index", index.read_bytes())
        storage.put(f"references/{profile_id}.flac", encode(audio.mean(axis=1), rate))
        db.add(member)
        db.commit()
    return profile_id


def remove(name: str) -> None:
    with session_factory()() as db:
        member = db.scalar(select(Member).join(VoiceProfile).where(
            Member.name == name, VoiceProfile.licence.is_not(None)))  # fmt: skip
        if member is None:
            raise SystemExit("There is no test voice with this name.")
        delete_voice(db, get_storage(), member)
        db.delete(member)
        db.commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("files", type=Path, nargs="*", help="weights, index and reference clip")
    parser.add_argument("--pitch", type=float, help="the voice's usual pitch in Hz")
    parser.add_argument("--licence")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    get_settings().data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    migrate()
    if args.remove:
        remove(args.name)
        print("Removed.")
    else:
        if len(args.files) != 3 or not args.pitch or not args.licence:
            parser.error("give the weights, index and reference clip, --pitch and --licence")
        weights, index, reference = args.files
        add(args.name, weights, index, reference, args.pitch, args.licence)
        print("Added. Start the app to use it.")
