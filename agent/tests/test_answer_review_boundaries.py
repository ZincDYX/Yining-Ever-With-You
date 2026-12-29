import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yining_agent import acting, answer_plan as ap, episode_flow
from yining_agent.preview import SpeechPreview, _identity
from yining_agent.question_evidence import Part, QuestionEvidence
from yining_agent.structured_output import response_format
from yining_agent.turn_proposal import Delivery


def make_review():
    parts = QuestionEvidence((Part("memory", "我偏爱哪种布料", "我", "current", frozenset({"e1"})),))
    data = {"玩家原話": "我偏爱哪种布料？", "player_profile": {}, "character": {}, "state": {},
            "evidence": {"e1": {"subject": "玩家本人", "value": "亚麻"}}}
    line = Delivery(speech="你喜欢亚麻", tone="gentle", gaze="player", strength=.6, move="speak",
                    refs=["e1"], face="neutral", gesture="none")
    item = ap.Item(q="q0", text=line.speech, refs=line.refs, role="player", status="memory", standalone=True)
    return line, data, parts, ap.Vote(readonly=True, items=[item], whole=False)


@pytest.mark.parametrize("approved,changed", [(False, True), (True, False), (False, False), (True, True)])
def test_no_reassembly_of_rejected_wording(monkeypatch, approved, changed):
    line, view, plan, vote = make_review()
    rejected = ap.evaluate(plan, view, vote, line.model_dump())
    assert not rejected.independent
    replacement = "我记得你选亚麻" if changed else line.speech
    calls = []

    async def ask(model, prompt, data, schema, stage):
        calls.append(stage)
        if schema is ap.Fix:
            return ap.Fix(items=[ap.Phrase(q="q0", text=replacement, refs=line.refs)])
        item = vote.items[0].model_copy(update={"text": replacement})
        return ap.Vote(readonly=True, whole=approved, items=[item])

    async def run():
        job = rejected.prepare(None, None, dict(view, 以寧草稿=line.model_dump()), {}, 4.)
        await job
        return await ap.assemble(None, None, view, rejected, line, [], {}, 3.)

    monkeypatch.setattr(ap, "_ask", ask)
    result = asyncio.run(run())
    assert bool(result) == (approved and changed)
    assert calls == ["part_repair", "speech_review"]


def test_no_speculation_for_a_record_with_an_expiry():
    line, data, plan, vote = make_review()
    vote.whole = True
    check = ap.evaluate(plan, data, vote, line.model_dump())
    row = SimpleNamespace(expires_at="tomorrow")
    book = SimpleNamespace(handles={"e1": row})
    assert check.records(line, book) is None
    row.expires_at = None
    assert check.records(line, book) == [row]


def test_fixed_repair_projection_refuses_to_drop_a_question(monkeypatch):
    async def fake(model, prompt, data, limit, *, schema, **kwargs):
        shape = response_format(SimpleNamespace(live_format="json_schema"), schema)
        assert shape["json_schema"]["schema"]["required"] == ["q0", "q1"]
        return json.dumps({"q0": {"text": "你喜欢亚麻", "refs": ["e1"]}})

    monkeypatch.setattr(ap, "request", fake)
    with pytest.raises(ValidationError):
        asyncio.run(ap._ask(None, ap.REPAIR, dict(question_evidence={"q0": {}, "q1": {}}), ap.Fix, "part_repair"))


def test_matching_full_voice_ticket_survives_a_shorter_prefix(monkeypatch):
    line, _, _, _ = make_review()
    direction = acting.direction_for_reserve(line, 0.)
    ticket = (_identity(SpeechPreview._body(line.speech, direction)), object())
    monkeypatch.setattr(episode_flow.live, "prefix", lambda text: text[:1])
    core = SimpleNamespace(preview=SimpleNamespace(start=lambda *args, **kwargs: None))
    assert episode_flow.ready_for_voice(core, line, SimpleNamespace(appraisal=[0]), ticket) is ticket
    assert not SpeechPreview.reusable(ticket, line.speech, dict(direction, rate=.75))
    assert not SpeechPreview.reusable(ticket, line.speech + "吧", direction)
