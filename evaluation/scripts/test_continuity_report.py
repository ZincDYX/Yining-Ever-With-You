"""Synthetic probe records only. Never start a client or contact a provider."""
import json
import sys

import pytest

from continuity_report import report, stats


def row(i, **fields):
    turn = dict(index=i, turn=f"t{i}", submittedMs=1000, seconds=5, state="Idle",
                firstPlaybackSeconds=1.2, text="private words", firstSignalSeconds=1.4,
                voicedFrames=10)
    return dict(turn, **fields)


def visit(folder, rows, day=1, *, pcm=(), muted=True, traces=None, closed=True):
    lines = [f"COURSE_PCM turn={key} timeMs={stamp} sample=480" for key, stamp in pcm]
    lines += ["COURSE_TURN " + json.dumps(turn) for turn in rows]
    lines += ['COURSE_IDLE {"initiative":"wait"}']
    if closed:
        lines += [f"COURSE_END day={day} count={len(rows)}"]
        if muted:
            lines += ["SILENT_PROBE master=0 frames=500"]
        lines += ["YINING_EXIT phase=course code=0 passed"]
    (folder / f"day{day}.log").write_text("\n".join(lines), encoding="utf8")
    if traces is not None:
        # course.result removes turn IDs in the exported JSON.
        data = [dict(unity={k: v for k, v in turn.items() if k != "turn"}, trace=trace)
                for turn, trace in zip(rows, traces)]
        (folder / f"day{day}.json").write_text(json.dumps(dict(day=day, turns=data)), encoding="utf8")


def test_pcm_pairs_by_day_and_turn_without_playback_or_rms_fallback(tmp_path):
    rows = [row(1), row(2), row(3), row(4, firstPlaybackSeconds=-1, state="Recovery")]
    pcm = [("intro", 1500), ("t1", 998), ("t1", 4000), ("t1", 3000), ("t2", 6100), ("t3", 3001)]
    visit(tmp_path, rows, pcm=pcm, traces=[
        dict(review_path="continuity", oral_draft_ms=600, oral_review_ms=900),
        dict(review_path="private words", oral_draft_ms=-1, oral_review_ms=500),
        dict(review_path="scene", oral_draft_ms=300),
    ])
    visit(tmp_path, [row(1)], 2, pcm=[("t1", 2400)])
    result = report(tmp_path)
    assert result["first_signal"]["pcm"] == dict(eligible=5, n=3, p50_ms=2000, p90_ms=2001,
                                                 within_2s=2, playback_without_signal_evidence=1)
    assert result["ambient_decisions"] == {"wait": 2}
    assert result["no_reply"] == 1 and result["missing_trace"] == 2
    assert result["agent"]["oral_draft_ms"]["n"] == 2
    assert result["agent"]["draft_to_review_ms"] == stats([300])
    assert result["review_paths"] == dict(continuity=1, scene=1, other=1, missing=2)
    assert "private words" not in json.dumps(result)


def test_no_signal_clock_for_legacy_mute_and_no_pooling_across_probes(tmp_path):
    visit(tmp_path, [row(1), row(2, firstPlaybackSeconds=-1, subtitleOnly=True)])
    visit(tmp_path, [row(1), row(2, voicedFrames=0)], 2, muted=False)
    visit(tmp_path, [row(1)], 3, pcm=[("t1", 3210)])
    result = report(tmp_path)
    clocks = result["first_signal"]
    assert clocks["unmeasured"]["n"] == 0 and clocks["unmeasured"]["within_2s"] is None
    assert clocks["source_rms"]["n"] == 1 and clocks["source_rms"]["eligible"] == 2
    assert clocks["pcm"]["p50_ms"] == 2210
    assert result["text_only"] == 1 and result["playback_start"]["n"] == 4


def test_explicit_cancellation_and_aborted_day_are_visible_but_separate(tmp_path):
    visit(tmp_path, [row(1, interrupted=True), row(2)], traces=[{}, {"error": "cancelled"}])
    visit(tmp_path, [row(1, state="Recovery")], 2, closed=False)
    result = report(tmp_path)
    assert result["submitted"] == result["cancelled"] == 2
    assert result["eligible"] == result["no_reply"] == 0
    assert result["visits"][1] == dict(day=2, closed=False, mute_verified=False, observed=1, recovery=1)
    assert result["playback_start"]["p50_ms"] is None


def test_no_observation_is_distinct_from_intentional_wait_or_error(tmp_path):
    visit(tmp_path, [])
    log = tmp_path / "day1.log"
    with log.open("a", encoding="utf8") as stream:
        stream.write('\nCOURSE_QUIET seconds=25 observations=0\n')
        stream.write('COURSE_IDLE {"initiative":"speak","error":"private words"}\n')
    result = report(tmp_path)
    assert result["quiet_windows_without_observation"] == 1
    assert result["ambient_decisions"] == dict(wait=1, failed=1)
    assert result["eligible"] == 0


def test_stale_export_and_ambiguous_turn_are_rejected(tmp_path):
    visit(tmp_path, [row(1, seconds=3)], traces=[{}])
    visit(tmp_path, [row(1)])
    with pytest.raises(ValueError, match="disagree"):
        report(tmp_path)
    visit(tmp_path, [row(1), row(2, turn="t1")])
    with pytest.raises(ValueError, match="ambiguous"):
        report(tmp_path)


def test_median_and_nearest_rank_p90():
    assert stats(range(1, 11)) == dict(n=10, p50_ms=5.5, p90_ms=9)


@pytest.mark.parametrize("pair", ["print", "permission"])
def test_paired_course_varies_only_history(monkeypatch, tmp_path, pair):
    import course

    captured = []
    monkeypatch.setattr(course, "visit", lambda *args, **kwargs: captured.append(args[3]))
    for day in ("1", "2"):
        for arm in ("A", "B"):
            monkeypatch.setattr(sys, "argv", ["course.py", str(tmp_path), "paired", "FullSystem",
                                             day, "--pair", f"{pair}-{arm}"])
            course.main()
    assert captured[0] != captured[1] and captured[2] == captured[3]
    assert captured[2][1][1].startswith("!quiet ") and captured[2][-1][0] == "direct"
    assert course.player_cases(captured[2]) == [captured[2][i] for i in (0, 2, 3)]
    assert {"review_path", "oral_release_ms", "first_content_ms"} <= set(course.TRACES)
