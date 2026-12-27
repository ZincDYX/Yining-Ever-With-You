"""Future invitations are attributed speech, not obligations or receipts."""
import pytest

from test_episodes import app, ask, command


@pytest.mark.parametrize("words,activity", [("下周一起去做陶器好嗎？", "做陶器"), ("我想約妳下次去溯溪。", "溯溪")])
def test_invitation_survives_without_inventing_a_commitment(tmp_path, words, activity):
    path = tmp_path / "proposal.db"
    with app(path) as (c, m):
        m.secondary = dict(subjects={"0": "我"}, direct=[0], citations={"0": "u0"})
        trace, frames, _ = ask(c, m, words, who="question", facts=[("我", "邀請", activity, "add", "", "proposal")])
        assert trace["fact_results"] == ["ADD"] and not trace["story_event"]
        assert not frames[-1]["actions"]
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        trace, frames, _ = ask(c, m, "之前有提過想一起做什麼？", day=2, recall=True, who="question",
                               grounded="memory", refs=["e0"], spoken=f"你有問我要不要一起{activity}啊。")
        assert not trace["error"] and not frames[-1]["actions"]
        entry = m.packet["evidence"]["e0"]
        assert entry["proposal"] and entry["source"] in words and entry["topic"] == activity
        assert not any(key in entry for key in ("experience", "event", "action", "shared"))
        assert not m.packet["continuity"]["opportunities"]


@pytest.mark.parametrize("notes,direct", [(True, []), (False, [0])])
def test_invitation_requires_direct_evidence_and_consent(notes, direct):
    with app(notes=notes) as (c, m):
        m.secondary = dict(subjects={"0": "我"}, direct=direct, citations={"0": "u0"})
        trace, _, _ = ask(c, m, "下月一起去划船嗎？", facts=[("我", "邀請", "划船", "add", "", "proposal")])
        assert not trace["fact_results"]
