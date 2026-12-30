"""Opt-in offline Mandarin rendering. Text and waveforms stay in memory."""

import base64
import inspect
import io
import os
import re
import struct
import subprocess
import wave
from functools import lru_cache
from itertools import chain
from pathlib import Path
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
VOICE = ("二十一岁的台湾女生，说台湾华语。声音圆润明亮，正常聊天的音量，发声清楚有力。"
         "像跟坐在身边的恋人讲话，轻重有变化，同一个意思连起来说，虚词顺着带过。只读台词。")

# Keep the character's identity while changing articulation independently of the script.
STILL_VOICE = "二十一岁的女生。清晰自然的普通话，收掉平时的地方口音。声音很稳。只读台词。"

DIRECTION = {
    "fond": "说到自己有点不好意思的地方才笑出来，前面说得很顺。",
    "clinging": "像在很近的地方耐心地哄恋人，真声清楚，嘴角带一点笑。说到最在意的字轻轻放慢，尾音安稳落下，不撒娇。",
    "still": "突然收起笑意，冷静地确认事实。用偏低的真声，字头清楚，声音平直。后半句放慢，尾音干净地落下。",
    "relieved": "剛放下心，忍不住笑出來。聲音輕快明亮，前面先鬆口氣，後半句笑著埋怨他。",
    "bright": "没忍住笑，开头亮一下，后面故意讲得很正经。",
    "curious": "刚听懂，顺势接话，只有想确认的那个词扬起来。",
    "gentle": "很熟的两个人随口接话，声音自然饱满，嘴角有一点笑意。",
    "questioning": "半信半疑，先顺着说，问到重点才慢下来。",
    "reserved": "不太想多说，音量正常，句尾收得干脆。",
    "soft": "有点委屈又在掩饰，正常发声，最后才轻下来。",
    "serious": "收起玩笑，语调放稳，想让对方听清的词说重一些。",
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


def _perform(renderer, body):
    """Offer a stable tone ID to opt-in adapters without parsing dialogue or prose."""
    voice = STILL_VOICE if body.tone == "still" else VOICE
    instruction = voice + DIRECTION.get(body.tone, DIRECTION["gentle"])
    # Pronunciation override for directed speech only (jīng yà). Keep the transcript intact.
    text = spoken_text(body.text).replace("驚訝", "惊亚").replace("惊讶", "惊亚")
    try:
        tone = inspect.signature(renderer).parameters.get("tone")
    except (TypeError, ValueError):
        tone = None
    if tone and tone.kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
        return renderer(text, instruction, tone=body.tone)
    return renderer(text, instruction)


def _checked_size(chunk, total=0):
    if not isinstance(chunk, bytes) or not chunk or len(chunk) % 2:
        raise ValueError("bad_voice_pcm")
    total += len(chunk)
    if total > SAMPLE_RATE * 2 * 60:
        raise ValueError("voice_too_long")
    return total


def directed_chunks(streamer, body, *, priority=None):
    """Validate mono 24 kHz signed PCM16 without buffering the full performance."""
    total = 0
    chunks = None
    release = priority.acquire() if priority else None
    try:
        chunks = iter(_perform(streamer, body))
        for chunk in chunks:
            total = _checked_size(chunk, total)
            if release and chunk.count(0) != len(chunk):
                release()
                release = None
            yield chunk
        if not total:
            raise ValueError("empty_voice")
    finally:
        if release:
            release()
        if hasattr(chunks, "close"):
            chunks.close()


def directed_voice(renderer, body):
    pcm = _perform(renderer, body)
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
        # A trailing quote, bracket or emoji can follow a complete breath.
        # Passing it alone to Kokoro yields silence after the stream started.
        if not any(ch.isalnum() for ch in part):
            continue
        words += part.strip()
        if len(words) >= 6 and (words.endswith(tuple("。！？!?…；;")) or
                                words.endswith(("，", ",")) and len(words) >= 9 or len(words) >= 15):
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
    model = so.OfflineTtsModelConfig(kokoro=kokoro, num_threads=2, provider="cpu")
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
    if not chunks:
        raise ValueError("voice_unavailable")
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


def windows_voice(body):
    """Use exactly the same offline fallback for preflight and game playback."""
    if os.name != "nt":
        raise ValueError("voice_unavailable")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("YINING_", "OPENAI_", "AZURE_"))}
    try:
        proc = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-File",
                               str(ROOT / "scripts/speech-local.ps1")],
                              input=(body.model_dump_json() + "\n").encode(), env=env,
                              timeout=16, capture_output=True, check=True,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.SubprocessError:
        raise ValueError("voice_unavailable") from None
    audio = base64.b64decode(proc.stdout.strip(), validate=True)
    if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise ValueError("invalid_wave")
    return audio


def wav(pcm):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        audio.writeframes(pcm)
    return output.getvalue()
