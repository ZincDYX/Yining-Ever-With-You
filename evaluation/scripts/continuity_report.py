"""Recompute Unity voice measurements offline. One JSON report per experiment folder.

Usage: python evaluation/scripts/continuity_report.py run-a run-b

Only closed visits enter the totals. Cancelled turns, ambient decisions and
incomplete visits are counted separately. within_2s is a count out of eligible
including missing replies, not a fraction of successful turns. A null count
means the probe had no usable signal clock. All clocks start at Unity submission,
except the Agent milestones, which share the server's own start. Percentiles use
observed samples only (median and nearest-rank P90). Never pool PCM, unmuted
AudioSource signal and playback start. None measures the physical speaker.
"""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
from statistics import median


STAGES = ("first_content_ms", "oral_draft_ms", "voice_requested_ms", "oral_review_ms",
          "oral_release_ms", "readings_started_ms", "input_ready_ms", "elapsed_ms")
PATHS = ("continuity", "grounded", "scene", "independent", "independent_extract", "judge")


def valid(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def stats(values):
    ordered = sorted(values)
    if not ordered:
        return dict(n=0, p50_ms=None, p90_ms=None)
    return dict(n=len(ordered), p50_ms=round(median(ordered), 2),
                p90_ms=round(ordered[math.ceil(.9 * len(ordered)) - 1], 2))


def parse_day(folder, day):
    """Unity's log owns the turn IDs. Some exporters remove them from the JSON."""
    log = folder / f"day{day}.log"
    text = log.read_text("utf-8-sig", errors="replace") if log.exists() else ""
    turns, idle, pcm = [], Counter(), defaultdict(list)
    for line in text.splitlines():
        if line.startswith(("COURSE_TURN ", "COURSE_IDLE ")):
            try:
                row = json.loads(line.split(" ", 1)[1])
            except json.JSONDecodeError:
                if "YINING_EXIT phase=course" in text:
                    raise
                break  # Process stopped while writing a line.
            if line.startswith("COURSE_TURN "):
                turns.append(row)
            else:
                action = row.get("initiative")
                if row.get("error") or row.get("state") == "Recovery":
                    idle["failed"] += 1
                else:
                    idle[action if action in ("wait", "watch", "offer", "speak") else "other"] += 1
        elif re.fullmatch(r"COURSE_QUIET seconds=\d+ observations=0", line):
            idle["windows_without_observation"] += 1
        elif match := re.fullmatch(r"COURSE_PCM turn=(\S+) timeMs=(\d+) sample=([1-9]\d*)", line):
            pcm[match[1]].append(int(match[2]))
    visit_file = folder / f"day{day}.json"
    end = re.findall(r"^COURSE_END day=(\d+) count=(\d+)$", text, re.M)
    exited = re.findall(r"^YINING_EXIT phase=course code=(-?\d+)\b", text, re.M) == ["0"]
    if not exited or end != [(str(day), str(len(turns)))]:
        return turns, {}, idle, pcm, False, False
    muted = bool(re.search(r"^SILENT_PROBE master=0 frames=[1-9]\d*$", text, re.M))
    visit = json.loads(visit_file.read_bytes()) if visit_file.exists() else {}
    if [t["index"] for t in turns] != list(range(1, len(turns) + 1)):
        raise ValueError("invalid player turn order")
    ids = [t["turn"] for t in turns if t.get("turn")]
    if len(set(ids)) != len(ids) or visit.get("day", day) != day:
        raise ValueError("ambiguous visit or turn")
    traces = {}
    for entry in visit.get("turns", []):
        saved = entry["unity"]
        index = saved["index"]
        if index in traces or not 1 <= index <= len(turns):
            raise ValueError("unmatched trace")
        # Pair within one visit only. A stale export must not supply timings.
        actual = turns[index - 1]
        if any(saved[k] != actual.get(k) for k in ("turn", "submittedMs", "seconds") if k in saved):
            raise ValueError("log and export disagree")
        traces[index] = entry.get("trace") or {}
    return turns, traces, idle, pcm, visit.get("exit", 0) == 0, muted


def first_pcm(turn, pcm):
    start, length = turn.get("submittedMs"), turn.get("seconds")
    if not (valid(start) and valid(length)):
        return None
    # One action can have speech on both sides of its receipt. The absolute
    # timestamp is truncated to milliseconds by Unity, hence the 1 ms tolerance.
    return min((t - start for t in pcm.get(turn.get("turn"), ())
                if 0 < t - start <= length * 1000 + 1), default=None)


def report(folder):
    days = sorted({int(m[1]) for p in folder.iterdir()
                   if (m := re.fullmatch(r"day([1-9]\d*)\.(?:json|log)", p.name))})
    if not days:
        raise ValueError("no Unity visits")
    visits, samples, paths, initiatives = [], defaultdict(list), Counter(), Counter()
    submitted = cancelled = no_reply = text_only = missing_trace = 0
    clocks = defaultdict(Counter)
    for day in days:
        turns, traces, idle, pcm, closed, muted = parse_day(folder, day)
        visits.append(dict(day=day, closed=closed, mute_verified=muted, observed=len(turns),
                           recovery=sum(t.get("state") == "Recovery" for t in turns)))
        if not closed:
            continue
        initiatives.update(idle)
        # Select the instrumentation once per day. Missing PCM for one turn
        # must never silently fall back to an earlier playback timestamp.
        clock = "unmeasured"
        if pcm:
            clock = "pcm"
        elif not muted and any(valid(t.get("firstSignalSeconds")) and t["firstSignalSeconds"] > 0
                               for t in turns):
            clock = "source_rms"
        for turn in turns:
            submitted += 1
            trace = traces.get(turn["index"], {})
            if (turn.get("interrupted") or turn.get("state") in ("Cancelled", "Canceled")
                    or trace.get("error") in ("cancelled", "canceled")):
                cancelled += 1
                continue
            missing_trace += not trace
            path = trace.get("review_path")
            paths[path if path in PATHS else ("other" if path else "missing")] += 1
            for field in STAGES:
                if valid(trace.get(field)):
                    samples[field].append(trace[field])
            draft, review = trace.get("oral_draft_ms"), trace.get("oral_review_ms")
            if valid(draft) and valid(review) and review >= draft:
                samples["draft_to_review_ms"].append(review - draft)

            counter = clocks[clock]
            counter["eligible"] += 1
            play = turn.get("firstPlaybackSeconds")
            if not valid(play) or play <= 0:
                if turn.get("error") or turn.get("state") == "Recovery" or not turn.get("text"):
                    no_reply += 1
                else:
                    text_only += 1
                continue
            samples["playback_ms"].append(play * 1000)
            signal = None
            if clock == "pcm":
                signal = first_pcm(turn, pcm)
            elif clock == "source_rms" and turn.get("voicedFrames", 0) > 0:
                rms = turn.get("firstSignalSeconds")
                if valid(rms) and 0 < rms <= turn["seconds"]:
                    signal = rms * 1000
            if signal is None:
                counter["playback_without_signal_evidence"] += 1
            else:
                samples[clock].append(signal)
    signals = {}
    for name, counts in clocks.items():
        values = samples[name]
        signals[name] = dict(counts, **stats(values),
                             within_2s=sum(t <= 2000 for t in values) if name != "unmeasured" else None)
    return dict(visits=visits, submitted=submitted, cancelled=cancelled, eligible=submitted - cancelled,
                no_reply=no_reply, text_only=text_only, missing_trace=missing_trace, review_paths=paths,
                quiet_windows_without_observation=initiatives.pop("windows_without_observation", 0),
                ambient_decisions=initiatives, first_signal=signals, playback_start=stats(samples["playback_ms"]),
                agent={k: stats(samples[k]) for k in (*STAGES, "draft_to_review_ms")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    args = parser.parse_args()
    reports = []
    for number, folder in enumerate(args.folders, 1):
        try:
            reports.append(report(folder))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            parser.error(f"experiment {number}: missing or inconsistent Unity log or export")
    print(json.dumps(reports[0] if len(reports) == 1 else reports, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
