"""Install only the four pinned CPU recognition files outside source control."""
import hashlib
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from mandarin_stream import DIRECTORY, FILES, MODEL, installed

URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2"
SHA256 = "5a2832047ea1f97dd0dc595b816c230c4bafad65cfc0341fa57517cadc50afd0"


def install():
    if installed():
        return
    DIRECTORY.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIRECTORY.parent) as folder:
        staging = Path(folder)
        archive = staging / "mandarin.tar.bz2"
        print("Downloading Mandarin Zipformer (127 MiB) ...", flush=True)
        with urllib.request.urlopen(URL, timeout=60) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
        # hashlib.file_digest is unavailable in the desktop launcher's Python 3.10.
        sha = hashlib.sha256()
        with archive.open("rb") as data:
            for block in iter(lambda: data.read(1024 * 1024), b""):
                sha.update(block)
        if sha.hexdigest() != SHA256:
            raise ValueError("Mandarin model download failed SHA-256 verification")
        with tarfile.open(archive, "r|bz2") as source:
            for member in source:
                name = member.name.rsplit("/", 1)[-1]
                if name in FILES and member.name == f"{MODEL}/{name}" and member.isfile():
                    with source.extractfile(member) as data, (staging / name).open("xb") as out:
                        shutil.copyfileobj(data, out)
        if not all((staging / name).is_file() for name in FILES):
            raise ValueError("Incomplete Mandarin model")
        DIRECTORY.mkdir(exist_ok=True)
        for name in FILES:
            (staging / name).replace(DIRECTORY / name)


if __name__ == "__main__":
    install()
    print("Ready:", MODEL)
