"""Future invitations are attributed speech, not obligations or receipts."""
import json

import pytest

from test_episodes import app, ask, command
from yining_agent import adjudication, episodes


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


@pytest.mark.parametrize("domain,words,activity", [
    ("proposal", "下次咱们去天台看星星吧。", "看星星"),
    ("proposal", "这周末一起去拍日落吗？", "拍日落"),
    ("proposal", "下個月，一起學花藝好嗎？", "學花藝"),
    ("experience", "我这学期学会了用陶轮。", "陶轮"),
])
@pytest.mark.parametrize("proof", ["exact", "incorrect", "absent"])
def test_report_binding_after_abstention_can_only_recover_supported_words(domain, words, activity, proof):
    with app() as (client, model):
        original = model._complete

        async def complete(job):
            prompt = adjudication.INVITATION_BINDINGS if domain == "proposal" else adjudication.REPORT_BINDINGS
            if job["messages"][0]["content"] == episodes.BOUNDARY + prompt:
                view = json.loads(job["messages"][-1]["content"])
                assert set(view) == {"player", "source_units", "properties"}
                assert view["properties"]["0"]["domain"] == domain
                unit = next(k for k, text in view["source_units"].items() if activity in text)
                if proof != "exact":
                    unit = "u2"
                row = [0, "invite", unit] if domain == "proposal" else [0, "我", unit, unit, True]
                return json.dumps(dict(rows=[] if proof == "absent" else [row]))
            return await original(job)

        model._complete = complete
        if words.endswith("？"):
            model.source_vote = dict(owner="unclear", presentation="request_display")
        trace, frames, _ = ask(client, model, words, approved=False, who="question" if words.endswith("？") else "self",
                               facts=[("我", "活动", activity, "add", "", domain)])
        assert trace["recovery"] == "report_binding"
        assert bool(trace["fact_results"]) == (proof == "exact")
        assert not frames[-1]["actions"] and not trace["story_event"]


@pytest.mark.parametrize("rows", [
    [[0, "other", "u0"]], [[1, "invite", "u0"]],
    [[0, "invite", "u0"], [0, "other", "u0"]], [[0, "invite", "u2"]]
])
def test_invitation_review_never_infers_a_grant_from_an_ambiguous_result(rows):
    from yining_agent.memory.facts import Claim
    result = adjudication.InvitationBindings(rows=rows)
    vote = result.bind([Claim("我", "活动", "看展", "add", "", "proposal")], "改天一起看展吧。")
    assert not vote.approved and not vote.action and not vote.mind and vote.event == "none"
