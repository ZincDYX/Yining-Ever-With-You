"""Fetch the public Base checkpoint. Never upload a reference or a line of dialogue."""
import hashlib
import json
import os

from qing_worker import WEIGHTS, references

REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
REVISION = "fd4b254389122332181a7c3db7f27e918eec64e3"
HASHES = {
    "model.safetensors": "38fc7fc51c5e776e840414b6fd443962e9411b9654888fd7913e4da643cb857c",
    "speech_tokenizer/model.safetensors": "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258",
}
FILES = [*HASHES, "config.json", "generation_config.json", "merges.txt", "preprocessor_config.json",
         "tokenizer_config.json", "vocab.json", "speech_tokenizer/config.json",
         "speech_tokenizer/configuration.json", "speech_tokenizer/preprocessor_config.json"]


def verify(folder):
    for name, digest in HASHES.items():
        sha = hashlib.sha256()
        with (folder / name).open("rb") as f:
            for block in iter(lambda: f.read(8 * 1024 * 1024), b""):
                sha.update(block)
        if sha.hexdigest() != digest:
            raise ValueError(f"Wrong Qwen weights: {name}. Check the 1.7B Base checkpoint.")
    config = json.loads((folder / "config.json").read_text("utf8"))
    if (config.get("tts_model_type"), config.get("tts_model_size")) != ("base", "1b7"):
        raise ValueError("Expected 1.7B Base")


def install():
    references()
    WEIGHTS.mkdir(parents=True, exist_ok=True)
    marker = WEIGHTS / "ready"
    marker.unlink(missing_ok=True)
    if not all((WEIGHTS / name).is_file() for name in FILES):
        os.environ.update(HF_HUB_DISABLE_IMPLICIT_TOKEN="1", HF_HUB_DISABLE_TELEMETRY="1",
                          HF_HUB_DISABLE_XET="1", HF_HOME=str(WEIGHTS.parent / "qing-cache"))
        from huggingface_hub import snapshot_download
        snapshot_download(repo_id=REPO, revision=REVISION, allow_patterns=FILES,
                          local_dir=str(WEIGHTS), token=False, max_workers=2)
    verify(WEIGHTS)
    from faster_qwen3_tts import FasterQwen3TTS
    from qwen_tts import Qwen3TTSModel
    from qing_worker import device_for
    import torch
    print("Qing ·", device_for(torch), "·", REPO)
    marker.write_text(REVISION + "\n", encoding="ascii")


if __name__ == "__main__":
    install()
