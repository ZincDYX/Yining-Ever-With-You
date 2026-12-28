import json

import pytest

from test_episodes import app, ask, memories
from yining_agent import occurrence_review
from yining_agent.memory.facts import Claim
from yining_agent.memory.proofs import source_units


@pytest.mark.parametrize("first,second,head,detail", [
    ("我周六去参加了市集", "换到一套木刻版画", "市集", "木刻版画"),
    ("我在天文馆做志愿者", "接待了三十名游客", "天文馆", "接待了三十名游客"),
])
@pytest.mark.parametrize("verdict", ["confirm", "reject", "swapped", "no_source"])
def test_occurrence_and_ownership_are_both_required(first, second, head, detail, verdict):
    sentence = first + "，" + second
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        model.source_vote = dict(owner="player", owner_words="我", presentation="unspecified",
                                 disclosures=["u0"], continuations=[["u0", "u1", "我"]])
        if verdict == "no_source":
            model.source_vote.update(continuations=[], disclosures=[])
        original = model._complete
        calls = []

        async def complete(job):
            if occurrence_review.INSTRUCTION in job["messages"][0]["content"]:
                calls.append(1)
                return json.dumps(dict(event="none", action=False, coverage=True, mind=True,
                                       occurrence="reject" if verdict == "reject" else "player_report",
                                       lead="u1" if verdict == "swapped" else "u0", detail="u1"))
            return await original(job)

        model._complete = complete
        facts = [Claim("我", "结果", detail, "add", "", "experience"),
                 Claim("我", "活动", head, "add", "", "experience")]
        trace, _, _ = ask(client, model, sentence, facts=facts)
        assert len(calls) == 1
        assert (trace.get("report_binding") == "confirmed") == (verdict == "confirm")
        assert [m["content"] for m in memories(client) if m["kind"] == "note"] == (
            [sentence] if verdict == "confirm" else [])


def test_pair_must_match_two_real_source_fragments():
    text = "我在河边散步，看到三只松鼠"
    one = Claim("我", "活动", "散步", "add", "", "experience")
    two = Claim("我", "见闻", "松鼠", "add", "", "experience")
    for invalid in (two._replace(subject="他"), two._replace(operation="update"),
                    two._replace(value="海鸥"), two._replace(value="河边"), two._replace(domain="attribute")):
        view = dict(player=text, source_units=source_units(text),
                    candidate=dict(action="none", facts=[one._asdict(), invalid._asdict()]))
        assert not occurrence_review.coordinates(view)
