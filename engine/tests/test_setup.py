from pathlib import Path

from scripts.setup import share_openmp


def test_openmp_is_shared_once_and_the_original_is_kept(tmp_path: Path):
    for folder in ("torch/lib", "faiss/.dylibs", "sklearn/.dylibs"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "libomp.dylib").write_text(folder)
    share_openmp(tmp_path)
    share_openmp(tmp_path)
    for package in ("faiss", "sklearn"):
        folder = tmp_path / package / ".dylibs"
        assert (folder / "libomp.dylib").read_text() == "torch/lib"
        assert (folder / "libomp.dylib.orig").read_text() == f"{package}/.dylibs"
