"""Local 24 kHz synthesis for the project's two fixed synthetic performances.

The process has no network API. Its only inputs are a line of dialogue and
the performance chosen by the Agent. No player audio or model keys are used.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = ROOT / "runtime/voices/qing-base"
ANCHORS = ROOT / "config/voice/qing"
TRANSCRIPT = "你幹嘛這樣看我啦，我只是想說陪你走回去啊。"
CHECKSUMS = {
    "day": "1d4ab315c05699bedff29fc94d8b1ab5a81cd33b6333140affa408752ca8548f",
    "still": "fac8d553cc585880e46df0d2a7748c9a96edbb4fa9b71b2f98fc3167ae8bb4cb",
}


def references():
    refs = {}
    for name, expected in CHECKSUMS.items():
        source = ANCHORS / f"{name}.wav"
        if hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            raise ValueError("reference mismatch")
        refs[name] = str(source)
    return refs


def performance_seed(tone):
    # Keep the sampling choices used when tuning each performance.
    return {"clinging": 712, "relieved": 88, "still": 33}.get(tone, 119)


def performance(text, instruction, cold):
    if not 1 <= len(text) <= 200:
        raise ValueError("invalid speech length")
    if cold and text.endswith(("？", "?")):
        text = text.rstrip("？?") + "。"
    style = ("年轻女生，清晰自然的普通话，收掉平时的地方口音。声音很稳。" if cold else
             "台灣國語，自然的台灣腔。年輕女生，用正常說話的音量跟身邊的人聊天。")
    return dict(text=text, language="Chinese", non_streaming_mode=True,
                max_new_tokens=min(340, max(66, len(text) * 7 + 22)),
                temperature=.77, top_p=.94, top_k=40), style + instruction.split("只读台词。")[-1]


def device_for(torch):
    if torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] >= 8:
        free, _ = torch.cuda.mem_get_info(0)
        if free >= 6 * 1024**3:
            return "cuda"
    return "cpu"


class Qing:
    def __init__(self, torch):
        self.refs = references()
        self.device = device_for(torch)
        self.prompts = {}
        torch.set_num_threads(2 if self.device == "cuda" else min(6, os.cpu_count() or 2))
        if self.device == "cuda":
            from faster_qwen3_tts import FasterQwen3TTS
            self.model = FasterQwen3TTS.from_pretrained(
                str(WEIGHTS), device="cuda", dtype=torch.bfloat16,
                attn_implementation="sdpa", max_seq_len=768, local_files_only=True)
        else:
            from qwen_tts import Qwen3TTSModel
            self.model = Qwen3TTSModel.from_pretrained(
                str(WEIGHTS), device_map="cpu", torch_dtype=torch.float32,
                attn_implementation="sdpa", local_files_only=True)

    def audio(self, text, instruction, cold):
        style = "still" if cold else "day"
        ref = self.refs[style]
        options, direction = performance(text, instruction, cold)
        if self.device == "cuda":
            for samples, rate, _ in self.model.generate_voice_clone_streaming(
                    **options, instruct=direction if instruction else None,
                    ref_audio=ref, ref_text=TRANSCRIPT,
                    append_silence=False, chunk_size=7):
                yield samples, rate
        else:
            # The official CPU path conditions on the same reference and text,
            # but does not implement the CUDA adapter's instruction or streaming.
            if style not in self.prompts:
                self.prompts[style] = self.model.create_voice_clone_prompt(
                    ref_audio=ref, ref_text=TRANSCRIPT)
            samples, rate = self.model.generate_voice_clone(
                **options, voice_clone_prompt=self.prompts[style])
            yield samples[0], rate

    def pcm(self, text, instruction, cold):
        import numpy as np
        started = False
        for samples, rate in self.audio(text, instruction, cold):
            x = np.asarray(samples, dtype=np.float32).reshape(-1)
            if rate != 24000 or not np.isfinite(x).all():
                raise ValueError("invalid audio")
            if not x.size:
                continue
            if not started:
                active = np.flatnonzero(np.abs(x) > .004)
                if not active.size:
                    continue
                x = x[max(0, active[0] - 1440):]
                started = True
            yield (np.clip(x * 1.3, -1, 1) * 32767).astype("<i2").tobytes()
        if not started:
            raise ValueError("empty audio")


def main():
    output, sys.stdout = sys.stdout, sys.stderr

    def send(**frame):
        print(json.dumps(frame, separators=(",", ":")), file=output, flush=True)

    try:
        import torch
        with torch.inference_mode():
            voice = Qing(torch)
            if voice.device == "cuda":
                for _ in voice.pcm("好啊。", "", False):
                    pass
    except Exception as exc:
        send(error=type(exc).__name__)
        return 1
    send(ready=voice.device)
    for line in sys.stdin:
        try:
            data = json.loads(line)
            tone = data["tone"]
            with torch.inference_mode():
                torch.manual_seed(performance_seed(tone))
                for pcm in voice.pcm(data["text"], data["instruction"], tone == "still"):
                    send(audio=base64.b64encode(pcm).decode("ascii"))
            send(done=True)
        except Exception as exc:
            send(error=type(exc).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
