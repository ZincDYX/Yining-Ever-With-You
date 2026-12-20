"""Opt-in offline Mandarin rendering. Text and waveforms stay in memory."""

import io
import os
import re
import struct
import wave
from functools import lru_cache
from itertools import chain
from threading import Lock, Thread

from .contracts import ROOT, SpeechStyle

MODEL = ROOT / "runtime/voices/kokoro-multi-lang-v1_1"
SAMPLE_RATE = 24000
SPEAKER = 9  # zf_007, one consistent voice across moods

# These small offsets describe performance, never infer intent from the player's text.
# Tone -> pitch multiplier at full intensity, relative gain, pause multiplier.
DELIVERY = {
    "fond": (1.014, .93, 1.13),
    "clinging": (1.009, .89, 1.29),
    "still": (.962, .84, 1.46),
    "relieved": (1.003, .92, 1.06),
    "bright": (1.036, 1.0, .78),
    "curious": (1.028, .97, .89),
    "gentle": (1.0, .93, 1.0),
    "questioning": (1.012, .89, 1.13),
    "reserved": (.977, .82, 1.23),
    "soft": (.969, .75, 1.32),
    "serious": (.959, .96, 1.19),
}


DIRECTION = {
    "fond": "偷偷跟恋人讲一件只想让他知道的事。前半句忍着笑，停半拍，最后几个字凑近轻声说。",
    "clinging": "吃醋了却故意笑得很甜，温柔得有点不自然。中间犹豫一拍，最后一句慢下来，压住一丝颤音。",
    "still": "很受伤，还在轻声哄恋人。开头像含着笑，停顿后笑意突然消失。平静、低声、清晰，尾音落得很轻。",
    "relieved": "误会解开了，先松一口气，声音渐渐放松，有点不好意思地笑着收尾。",
    "bright": "有点小得意，忍着笑。开头轻快些，末尾几个字反而放平。",
    "curious": "刚发现有意思的事，轻轻吸一口气，重读新发现，语尾稍微抬起。",
    "gentle": "面对面跟熟悉的人闲聊，声音放松亲近，句尾自然落下。",
    "questioning": "有点没听懂，心里不确定，试探地问清楚，别咄咄逼人。",
    "reserved": "话到嘴边停半拍，收住情绪，音量小一些。",
    "soft": "有点受伤，声音放轻，略慢，说到最后收住，忍着不哭。",
    "serious": "认真地讲清楚自己的感受。低一点，咬字清楚，句子之间停一下，不吼。",
}


def directed_voice(renderer, body):
    """An explicitly configured renderer returns mono 24 kHz signed PCM16."""
    instruction = ("用年轻女生自然的中文口语，在安静的卧室跟身边的恋人说话。"
                   "声音清晰，别用播音腔，别念指示。" + DIRECTION.get(body.tone, DIRECTION["gentle"]))
    pcm = renderer(body.text, instruction)
    if not isinstance(pcm, bytes) or not 2 <= len(pcm) <= SAMPLE_RATE * 120 or len(pcm) % 2:
        raise ValueError("bad_voice_pcm")
    return wav(pcm)


def delivery(expression):
    pitch, volume, _ = DELIVERY.get(expression.tone, DELIVERY["gentle"])
    strength = .4 + .6 * expression.weight
    return SpeechStyle(tone=expression.tone, rate=expression.rate,
                       pitch=round(1 + (pitch - 1) * strength, 4),
                       volume=round(.93 + (volume - .93) * strength, 4))


def phrases(text):
    """Keep words and short interjections attached. Split at breaths, not every comma."""
    words = ""
    for part in re.findall(r"[^，、,；;。！？!?…\n]+[，、,；;。！？!?…\n]*", text):
        words += part.strip()
        if len(words) >= 6 and (words.endswith(tuple("。！？!?…；;")) or len(words) >= 15):
            yield words
            words = ""
    if words:
        yield words


def pace(style, words, index):
    pause = 310 if words.endswith("…") else 112 if words.endswith(("，", "、", ",")) else 188
    beats = DELIVERY.get(style.tone, DELIVERY["gentle"])[2]
    # Excited pickup followed by a flatter punchline. Preserve Mandarin lexical tones.
    lively = style.tone in ("bright", "curious")
    speed = style.rate * ((1.045 if index == 0 else .97) if lively else 1)
    pitch = style.pitch * (.98 if lively and index > 0 else 1)
    return speed, pitch, round(pause * beats)


_loading = Lock()
UNAVAILABLE = (ImportError, OSError, RuntimeError, ValueError, StopIteration)


def installed():
    required = ("model.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt",
                "lexicon-zh.txt", "number-zh.fst")
    return os.getenv("YINING_VOICE_ENGINE") != "windows" and all(
        (MODEL / name).is_file() for name in required)


def preload():
    # On Windows the first NumPy extension import may wait for a blocking stdin
    # reader. Initialize it before the launcher's shutdown watcher starts.
    try:
        import numpy  # noqa: F401
    except (ImportError, OSError):
        return
    Thread(target=warmup, name="load-voice", daemon=True).start()


def warmup():
    try:
        with _loading:
            engine()
    except UNAVAILABLE:
        pass  # The first request will retry, then select the Windows voice if needed.


@lru_cache(maxsize=1)
def engine():
    import sherpa_onnx as so
    from opencc import OpenCC

    kokoro = so.OfflineTtsKokoroModelConfig(
        model=str(MODEL / "model.onnx"), voices=str(MODEL / "voices.bin"),
        tokens=str(MODEL / "tokens.txt"),
        lexicon=f"{MODEL}/lexicon-us-en.txt,{MODEL}/lexicon-zh.txt")
    model = so.OfflineTtsModelConfig(kokoro=kokoro, num_threads=4, provider="cpu")
    config = so.OfflineTtsConfig(model=model, rule_fsts=str(MODEL / "number-zh.fst"))
    if not config.validate():
        raise ValueError("voice_assets_invalid")
    return so.OfflineTts(config), OpenCC("t2s")


def render(body):
    """Yield little-endian, mono PCM16 in breath-sized chunks."""
    import numpy as np

    with _loading:
        tts, convert = engine()
    # Preserve the original Traditional Chinese subtitle and memory verbatim.
    text = convert.convert(body.text).replace("……", "…").replace("...", "…")
    chunks = list(phrases(text))
    total = 0
    for i, words in enumerate(chunks):
        speed, pitch, pause = pace(body, words, i)
        # Counteract the tempo change from the small resampling pitch shift.
        audio = tts.generate(words.replace("…", "，"), sid=SPEAKER, speed=speed / pitch)
        x = np.asarray(audio.samples, dtype=np.float32)
        voiced = np.flatnonzero(np.abs(x) > .006)
        if audio.sample_rate != SAMPLE_RATE or voiced.size == 0 or not np.isfinite(x).all():
            raise ValueError("voice_unavailable")
        x = x[max(0, voiced[0] - 720):voiced[-1] + 1080]
        if pitch != 1:
            x = np.interp(np.arange(0, len(x), pitch), np.arange(len(x)), x)
        fade = np.linspace(0, 1, min(120, len(x) // 2))
        if len(fade):
            x[:len(fade)] *= fade
            x[-len(fade):] *= fade[::-1]
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        if i + 1 < len(chunks):
            pcm += bytes(SAMPLE_RATE * pause // 1000 * 2)
        total += len(pcm)
        if total > SAMPLE_RATE * 2 * 60:
            raise ValueError("voice_too_long")
        yield pcm


def frames(first, remaining):
    """Use the same interruption-safe protocol as the Azure proxy."""
    for chunk in chain((first,), remaining):
        for offset in range(0, len(chunk), 4096):
            piece = chunk[offset:offset + 4096]
            yield struct.pack("<I", len(piece)) + piece
    yield bytes(4)


def wav(pcm):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        audio.writeframes(pcm)
    return output.getvalue()
