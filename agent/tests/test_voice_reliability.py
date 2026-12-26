"""Voice failure and interruption tests with synthetic PCM and in-memory workers."""
import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace
import wave

import pytest


@pytest.fixture(autouse=True)
def scripts(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))


def worker(*audio, done=False):
    frames = [{"ready": "cpu"}, *({"audio": base64.b64encode(x).decode()} for x in audio)]
    if done:
        frames.append({"done": True})
    return SimpleNamespace(
        stdin=io.BytesIO(), stdout=io.BytesIO(b"".join(json.dumps(f).encode() + b"\n" for f in frames)),
        poll=lambda: None, terminate=lambda: None, wait=lambda timeout: 0,
    )


@pytest.mark.parametrize("failure", ["idle", "mid_line", "interrupted"])
def test_restart_does_not_replay_or_blend_old_lines(monkeypatch, failure):
    import qing_voice as qing
    old, new = worker(b"aa"), worker(b"bb", done=True)
    workers = iter([old, new])
    monkeypatch.setattr(qing, "spawn", lambda: next(workers))
    voice = qing.QingVoice()
    try:
        voice.start()
        if failure == "idle":
            old.poll = lambda: 1
        else:
            line = voice.stream("第一句", "")
            assert next(line) == b"aa"
            if failure == "interrupted":
                line.close()
            else:
                with pytest.raises(RuntimeError, match="voice unavailable"):
                    next(line)
        assert list(voice.stream("第二句", "", tone="still")) == [b"bb"]
        assert old.stdout.closed and old.stdin.closed
        assert json.loads(new.stdin.getvalue()) == dict(text="第二句", tone="still", instruction="")
    finally:
        voice.stop()
    with pytest.raises(RuntimeError, match="voice stopped"):
        list(voice.stream("已停止", ""))


def test_repeated_worker_failure_has_a_restart_limit(monkeypatch):
    import qing_voice as qing
    workers = iter([worker(), worker()])
    monkeypatch.setattr(qing, "spawn", lambda: next(workers))
    voice = qing.QingVoice()
    voice.start()
    for _ in range(2):
        with pytest.raises(RuntimeError, match="voice unavailable"):
            list(voice.stream("早安", ""))
    with pytest.raises(RuntimeError, match="voice stopped"):
        list(voice.stream("晚安", ""))


def test_incremental_asr_accepts_gain_changes_but_restarts_on_changed_prefix():
    import mandarin_stream
    np = pytest.importorskip("numpy")
    streams = []

    def create_stream():
        sizes = []
        streams.append(sizes)
        return SimpleNamespace(accept_waveform=lambda rate, x: sizes.append(len(x)), input_finished=lambda: None)

    recognizer = SimpleNamespace(create_stream=create_stream, is_ready=lambda s: False, get_result=lambda s: "")
    decoder = mandarin_stream.MandarinStream(recognizer)

    def send(samples, partial):
        clip = io.BytesIO()
        with wave.open(clip, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(np.asarray(samples, dtype="<i2").tobytes())
        clip.seek(0)
        decoder.transcribe(clip, "a" * 32, partial)

    ramp = np.arange(4097)
    send(ramp[:1501] * 4, True)
    send(ramp[:2500] * 2, True)
    send(ramp[::-1], False)
    assert streams == [[3200, 1501, 999], [3200, 4097, 8000]]
