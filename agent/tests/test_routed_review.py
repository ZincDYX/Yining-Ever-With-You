"""Exercise split SSE, late changes, closed schemas and source isolation without network."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from test_episodes import app, ask
from test_turn_proposal import plain
from test_verified_opening import Preview
from yining_agent import episodes, reactions, source_scope, speech_scope
from yining_agent.review_contracts import IMMEDIATE, SourceWire
from yining_agent.structured_output import response_format


def vote(**changes):
    return json.dumps(dict(dict(scope="present", roles="aligned", supported=True,
                                independent=True, complete=True), **changes))


def view(text="今天感觉轻松多了。"):
    return {"玩家原話": text, "以寧草稿": {"refs": [], "speech": "有鬆口氣嗎？", "move": "speak"},
            "character": {}, "scene": {}, "evidence": {}}


@pytest.mark.parametrize("fields, issue", [
    ({"supported": False}, "unsupported"), ({"roles": "swapped"}, "owner"), ({"complete": False}, "missing"),
])
def test_negative_verdict_is_reusable_but_cannot_publish(fields, issue):
    scope, audit = speech_scope.immediate_result(vote(**fields), view())
    assert audit.speech == issue and not audit.independent
    assert not scope.questions and not scope.disclosures


def test_current_approval_cannot_cover_questions_or_unsupported_authority():
    for data in (vote(scope="other"), vote(independent=False)):
        assert speech_scope.immediate_result(data, view()) is None
    assert speech_scope.immediate_result(vote(), view("现在呢？")) is None
    data = view()
    data["以寧草稿"]["refs"] = ["e0"]
    assert speech_scope.immediate_result(vote(), data) is None
    with pytest.raises(ValidationError):
        speech_scope.immediate_result(vote(action=True), view())


def test_declared_route_does_not_grant_early_permission_or_survive_retry():
    opening = SimpleNamespace(header=None, closed=False)
    first = speech_scope.FirstReview(opening)
    line = view()["以寧草稿"]
    assert not first.route("present", {"speech": "不完整"}, "今天很开心", lambda _: view(), {})
    assert first.route("present", line, "今天很开心", lambda _: view(), {})
    first.vote = object()
    assert first.reuse(view()) is None
    opening.header = object()
    first.offer(view())
    assert first.reuse(view()) is first.vote
    first.withdraw()
    assert first.reuse(view()) is None


@pytest.mark.parametrize("mode, text, refs", [
    ("present", "之前带的什么颜色？", []), ("evidence", "說說最近的事情", []),
    ("present", "还记得吗", ["e7"]), ("full", "那个", []), ("unexpected", "测试", []),
])
def test_unbound_scope_skips_combined_review(mode, text, refs):
    first = speech_scope.FirstReview(None)
    line = dict(view()["以寧草稿"], refs=refs)
    assert first.route(mode, line, text, lambda _: pytest.fail("unexpected present review"), {})
    assert first.view is None and first.ready.is_set()


def test_wire_schema_round_trip_checks_source_spans_again():
    strict = SimpleNamespace(live_format="json_schema")
    spec = response_format(strict, SourceWire)["json_schema"]["schema"]
    assert all(not item["additionalProperties"] for item in spec["$defs"].values())
    data = dict(owner="player", owner_words="我", subjects=[], items=[], presentation="unspecified",
                veto_words="", disclosures=[], question="other", premise="", continuations=[],
                questions=[dict(kind="memory", span="u0")])
    player = "我做的是哪个图案？"
    def ground():
        wire = SourceWire.model_validate(data)
        return source_scope.SourceScope.model_validate(wire.project(), context={"player": player}).grounded(player)
    assert len(ground().questions) == 1
    data["questions"][0]["span"] = "u9"
    with pytest.raises(ValidationError, match="distinct spans"):
        ground()


def test_speech_review_overlaps_style_but_playback_waits_for_authorized_header():
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        original = model._complete
        voted = asyncio.Event()
        signs = []

        async def complete(job):
            if IMMEDIATE in job["messages"][0]["content"]:
                data = json.loads(job["messages"][-1]["content"])
                assert "evidence" not in data
                assert set(data["以寧草稿"]) == {"speech", "move"}
                voted.set()
                return vote()
            return await original(job)

        async def events(job):
            system = job["messages"][0]["content"]
            if not system.startswith(episodes.READ):
                yield await complete(job)
                return
            row = json.loads(await original(job))
            line = row.pop("delivery")
            header = dict(route="present", delivery=line, hide=0, period="current")
            for key in ("who", "event", "recall", "select", "action", "target"):
                header[key] = row.pop(key)
            header["independent"] = True
            raw = json.dumps(header)
            cut = raw.index('"tone"')
            yield raw[:cut]
            await asyncio.wait_for(voted.wait(), 2)
            signs.append(reactions.published() is None and not preview.started)
            yield raw[cut:-1] + ","
            await asyncio.wait_for(preview.approval.wait(), 2)
            signs.append(reactions.published() is not None)
            yield json.dumps(row)[1:]

        model._complete, model.events = complete, events
        spoken = "那我們就慢慢來吧。"
        trace, _, _ = ask(client, model, "今天总算能放松了。", spoken=spoken, update=plain(spoken))
        assert signs == [True, True], trace
        assert trace["speech_route"] == "present"
        assert len(preview.commits) == 1 and preview.started == [spoken]
