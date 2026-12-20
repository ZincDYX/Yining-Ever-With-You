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


# Direct an actor in a single scene. Keep the timbre constant across turns.
VOICE = ("二十一岁女生，自然的中文，淡淡的台湾口音。声音清透柔软，轻轻带气，"
         "中音区，像在很近的地方跟恋人说话。按意思连着说，虚词轻轻带过，只读台词。")

DIRECTION = {
    "fond": "像藏了个小秘密，忍着笑把开头带过去，最后几个字靠近了说。",
    "clinging": "明明吃醋了，还想逗对方。开头很轻快，问到最在意的地方，笑意才慢慢消失。",
    "still": "很平静，轻得像在哄对方。只在转念处缓一下，后半句更低、更近，笑意收干净。",
    "relieved": "轻轻松一口气，后面几个字带着不好意思的笑，一口气说完。",
    "bright": "像突然忍不住笑了，语速快一点，最后那句玩笑说得特别正经。",
    "curious": "忍不住凑近问一句，重音只落在想弄明白的那个词上。",
    "gentle": "放松地接话，声音里有一点笑，尾音自然落下。",
    "questioning": "半信半疑，小声确认一下，前面说得快些，最后那个词问得很轻。",
    "reserved": "话到嘴边又收住了，语气有点疏远，字与字之间还是连起来的。",
    "soft": "有点委屈，又不太想让人听出来。轻声连着说完，声音慢慢收小。",
    "serious": "收起玩笑，声音微微低下来，最重要的词才说得重一点。",
}


def spoken_text(text):
    """Give a single boundary to the synthesizer without touching subtitle or memory."""
    text = re.sub(r"…+|[.]{3,}", "…", text)
    text = re.sub(r"([，,。！？!?])\s*…|…\s*([，,。！？!?])", r"\1\2", text)
    return text.strip("… ").replace("…", "，") or text


def ease_pauses(pcm, tone):
    """Shorten only long, near-silent interiors. Preserve attacks, breaths and tails."""
    # Signed PCM16 little-endian, 10 ms windows. A single peak above -55 dBFS
    # protects the whole window. Leave both ends of every quiet run intact.
    keep = {"still": 46, "soft": 41, "clinging": 38, "reserved": 41,
            "bright": 22, "curious": 25}.get(tone, 30)
    size = SAMPLE_RATE // 100 * 2
    if len(pcm) <= (keep + 10) * size:
        return pcm
    windows = memoryview(pcm)
    start = None
    parts = []
    cursor = 0
    for offset in range(0, len(pcm) - size + 1, size):
        frame = windows[offset:offset + size].cast("h")
        if max(frame) <= 56 and min(frame) >= -56:
            if start is None:
                start = offset
            continue
        if start and offset - start >= (keep + 10) * size:
            parts.append(windows[cursor:start + keep // 2 * size])
            cursor = offset - (keep - keep // 2) * size
        start = None
    if not parts:
        return pcm
    parts.append(windows[cursor:])
    return b"".join(parts)


def _performance(body):
    instruction = VOICE + DIRECTION.get(body.tone, DIRECTION["gentle"])
    return spoken_text(body.text), instruction


def _checked_size(chunk, total=0):
    if not isinstance(chunk, bytes) or not chunk or len(chunk) % 2:
        raise ValueError("bad_voice_pcm")
    total += len(chunk)
    if total > SAMPLE_RATE * 2 * 60:
        raise ValueError("voice_too_long")
    return total


def directed_chunks(streamer, body):
    """Validate mono 24 kHz signed PCM16 without buffering the full performance."""
    total = 0
    chunks = iter(streamer(*_performance(body)))
    try:
        for chunk in chunks:
            total = _checked_size(chunk, total)
            yield chunk
        if not total:
            raise ValueError("empty_voice")
    finally:
        if hasattr(chunks, "close"):
            chunks.close()


def directed_voice(renderer, body):
    pcm = renderer(*_performance(body))
    _checked_size(pcm)
    return wav(ease_pauses(pcm, body.tone))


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
    text = convert.convert(spoken_text(body.text))
    chunks = list(phrases(text))
    total = 0
    for i, words in enumerate(chunks):
        speed, pitch, pause = pace(body, words, i)
        # Counteract the tempo change from the small resampling pitch shift.
        audio = tts.generate(words, sid=SPEAKER, speed=speed / pitch)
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
