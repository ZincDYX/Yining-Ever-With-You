"""Exercise split SSE, late changes, closed schemas and source isolation without network."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from test_episodes import app, ask
from test_turn_proposal import plain
from test_verified_opening import Preview
from yining_agent import deferred, episodes, oral, reactions, source_scope, speech_scope
from yining_agent.memory import journal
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


@pytest.mark.parametrize("unavailable", [False, True])
def test_speech_review_overlaps_style_but_playback_waits_for_authorized_header(unavailable):
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        original = model._complete
        voted = asyncio.Event()
        signs = []
        reads = []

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
            reads.append(1)
            if unavailable and len(reads) == 1:
                httpx.Response(503, request=httpx.Request("POST", model.url)).raise_for_status()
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
        assert len(reads) == 1 + int(unavailable)
        assert trace["speech_route"] == "present"
        assert len(preview.commits) == 1 and preview.started == [spoken]


@pytest.mark.parametrize("name", ["facts", "new_facts"])
@pytest.mark.parametrize("operation", ["update", "correct", "temporary"])
def test_whole_packet_never_grants_speech_before_known_change(name, operation):
    row = dict(route="present", delivery=dict(move="speak", refs=[], speech="好喔。", tone="gentle",
               face="happy", strength=.5, gaze="player", gesture="none"),
               period="current", who="self", event="none", recall=False, select=[], action="none",
               target="", hide=1, independent=True)
    row[name] = [["我", "颜色", "蓝色", "add", ""]]
    assert oral.Header.read(row)
    row[name][0][3] = operation
    assert oral.Header.read(row) is None


def test_rate_limit_before_input_vote_keeps_the_original_for_later_review():
    from test_deferred_review import fake

    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        core = client.app.state.core
        preview = core.preview = Preview()
        original = model._complete
        rejected = asyncio.Event()
        text = "我最喜欢的乐器是竖琴。"

        async def congested(job):
            if IMMEDIATE in job["messages"][0]["content"]:
                rejected.set()
                response = httpx.Response(429, headers={"Retry-After": "60"},
                                          request=httpx.Request("POST", "http://127.0.0.1"))
                response.raise_for_status()
            return await original(job)

        async def events(job):
            row = json.loads(await original(job))
            header = dict(route="present", delivery=row.pop("delivery"), hide=0, period="current")
            for key in ("who", "event", "recall", "select", "action", "target"):
                header[key] = row.pop(key)
            header["independent"] = True
            yield json.dumps(header)[:-1] + ","
            await asyncio.wait_for(rejected.wait(), 2)
            yield json.dumps(row)[1:]

        model._complete, model.events = congested, events
        words = "你也喜歡它的聲音喔？"
        trace, _, body = ask(client, model, text, spoken=words, update=plain(words),
                             facts=[("我", "乐器", "竖琴", "add", "")])
        assert trace["error"] == "http_429" and not preview.commits
        with core.store.transaction() as db:
            assert journal.pending(db, "case", body["turn_id"])
            assert not core.store.list(db, "case")
        assert not asyncio.run(deferred.recover_one(core))
        model._rate_gate = None
        calls = fake(model, [dict(subject="我", attribute="乐器", domain="attribute",
                                  value="竖琴", units=["u0"])], [True])
        assert asyncio.run(deferred.recover_one(core))
        assert len(calls) == 2
        with core.store.transaction() as db:
            assert not journal.pending(db, "case", body["turn_id"])
            assert [item.value for item in core.store.list(db, "case")] == ["竖琴"]
