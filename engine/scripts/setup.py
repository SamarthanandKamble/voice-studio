"""Download the pinned RVC code and model files. Safe to run again: finished files are skipped.

python -m scripts.setup
"""

import hashlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from studio.config import get_settings

RVC_REPO = "https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI"
RVC_COMMIT = "18fe9fc8e820b9845cdfdb3b20409f5f4b17113c"
_HF = (
    "https://huggingface.co/lj1995/VoiceConversionWebUI/resolve/"
    "e6d0c1a17da07c33557852f9dfa2bd44cc75737d/"
)
_ASTRA = (
    "https://raw.githubusercontent.com/KdaiP/AstraF0/"
    "f1b4d62dc9e71cae825133b83aad1dfa58d81478/astraf0/astraf0.pt"
)
_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
_PYANNOTE = "https://huggingface.co/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0/resolve/main/"

# (address, path inside vendor/rvc, SHA-256 or None for small text files)
RVC_FILES: list[tuple[str, str, str | None]] = [
    (_ASTRA, "assets/astraf0.pt",
     "439ea8a8d2b98ae8b58ac2ea72cbe0ece6b260b7a388293943bd68bd4edbf3c1"),
    (_HF + "hubert_base/config.json", "assets/hubert_base/config.json", None),
    (_HF + "hubert_base/preprocessor_config.json",
     "assets/hubert_base/preprocessor_config.json", None),
    (_HF + "hubert_base/pytorch_model.bin", "assets/hubert_base/pytorch_model.bin",
     "cc8c20f4b90a520757260197a3ff2505705a7adbd20ad9eeaa4e1a9b38442ef5"),
    (_HF + "pretrained_v2/f0G40k.pth", "assets/pretrained_v2/f0G40k.pth",
     "3b2c44035e782c4b14ddc0bede9e2f4a724d025cd073f736d4f43708453adfcb"),
    (_HF + "pretrained_v2/f0D40k.pth", "assets/pretrained_v2/f0D40k.pth",
     "6b6ab091e70801b28e3f41f335f2fc5f3f35c75b39ae2628d419644ec2b0fa09"),
    (_HF + "mute.zip", "logs/mute.zip",
     "ee948e85213e4ed2f2ba2f8dfcee810bfd0b63131d91450e920bbe1cbd0321d0"),
]  # fmt: skip
SPEECH_FILES: list[tuple[str, str, str | None]] = [
    (_SHERPA + "asr-models/silero_vad.onnx", "silero_vad.onnx",
     "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
    (_SHERPA + "speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx",
     "wespeaker_en_voxceleb_resnet34_LM.onnx",
     "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b"),
    (_PYANNOTE + "model.onnx", "pyannote_segmentation_3_0.onnx",
     "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"),
]  # fmt: skip


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch(url: str, target: Path, sha256: str | None) -> None:
    if target.is_file() and (sha256 is None or _digest(target) == sha256):
        return
    print(f"Downloading {target.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as file:
        shutil.copyfileobj(response, file)
    if sha256 is not None and _digest(partial) != sha256:
        partial.unlink()
        raise SystemExit(f"{target.name} does not match its expected checksum")
    partial.replace(target)


def install_rvc(target: Path) -> None:
    if (target / "infer" / "rtrvc.py").is_file():
        return
    print("Downloading RVC")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        clone = Path(folder) / "rvc"
        clone.mkdir()
        for command in (
            ["git", "init", "-q"],
            ["git", "fetch", "-q", "--depth", "1", RVC_REPO, RVC_COMMIT],
            ["git", "checkout", "-q", "FETCH_HEAD"],
        ):
            subprocess.run(command, cwd=clone, check=True)
        for patch in sorted((Path(__file__).parent.parent / "patches").glob("*.patch")):
            subprocess.run(["git", "apply", str(patch.resolve())], cwd=clone, check=True)
        clone.replace(target)


def share_openmp(packages: Path) -> None:
    """macOS only. PyTorch, FAISS and scikit-learn each bring a copy of the OpenMP library, and
    using two copies in one process crashes it. Point them all at PyTorch's copy."""
    shared = packages / "torch" / "lib" / "libomp.dylib"
    for package in ("faiss", "sklearn"):
        copy = packages / package / ".dylibs" / "libomp.dylib"
        if shared.is_file() and copy.is_file() and not copy.is_symlink():
            copy.rename(copy.with_name("libomp.dylib.orig"))
            copy.symlink_to(shared)
            print(f"{package} now uses PyTorch's OpenMP library")


def main() -> None:
    settings = get_settings()
    if sys.platform == "darwin":
        if sys.prefix == sys.base_prefix:
            raise SystemExit("Create and activate a virtual environment first. See README.md.")
        share_openmp(Path(sysconfig.get_paths()["platlib"]))
    install_rvc(settings.rvc_dir)
    for url, name, sha256 in RVC_FILES:
        fetch(url, settings.rvc_dir / name, sha256)
    if not (settings.rvc_dir / "logs" / "mute" / "0_gt_wavs").is_dir():
        with zipfile.ZipFile(settings.rvc_dir / "logs" / "mute.zip") as archive:
            archive.extractall(settings.rvc_dir / "logs")
    for url, name, sha256 in SPEECH_FILES:
        fetch(url, settings.speech_model_dir / name, sha256)
    print("Ready")


if __name__ == "__main__":
    main()
