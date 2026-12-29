"""An empty actor proposal cannot attest to the completeness of the source."""
import asyncio
import json
from time import perf_counter
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from test_deferred_review import setup
from test_input_journal import NOW, request
from test_journal_resume import reopen
from yining_agent import adjudication, deferred, episodes, input_wire
from yining_agent.dialogue import Dialogue
from yining_agent.memory import coordinates, journal
from yining_agent.memory.facts import Claim
from yining_agent.memory.proofs import source_units
from yining_agent.source_scope import SourceScope
from yining_agent.structured_output import response_format
from yining_agent.turn_input import Confirmed, InputLane


TEXT = "我的专业是声学。我同学的专业也是声学。你呢？"
FIRST = dict(subject="我", attribute="专业", value="声学", domain="attribute")
SECOND = dict(FIRST, subject="我同学")
EMPTY = dict(event="none", approved=[], coverage=True, action=False, mind=False)


def review(view, fields):
    wire, message = input_wire.contract(input_wire.InventoryAudit, view, adjudication.INPUT)
    assert input_wire.INVENTORY in message
    assert adjudication.COVERAGE_CHECKS not in message and adjudication.STATE_CHECKS in message
    spec = response_format(SimpleNamespace(live_format="json_schema"), wire)["json_schema"]["schema"]
    assert spec["required"][:len(fields)] == list(view["source_units"])
    assert spec["additionalProperties"] is False
    with pytest.raises(ValidationError):
        wire.model_validate({**EMPTY, **fields, "approved": [0]})
    vote = wire.model_validate({**EMPTY, **fields}).project(view)
    return input_wire.InventoryAudit.model_validate(vote, context=view)


def turn(core, text, fields, *, source=None, claims=()):
    req = request()
    req.input.text = text
    read = episodes.Reading(who="self", event="none", confidence=.99, facts=list(claims), recall=False,
                            appraisal=None, feeling=None, reliability=None)
    reader = dict(player=text, source="text", senses={}, pointing={}, objects={}, evidence={},
                  state={}, continuity={"opportunities": []})
    calls = []

    async def audit(model, message, view, schema, trace, timer):
        calls.append(timer)
        assert schema is input_wire.InventoryAudit and view["source_units"] == source_units(text)
        assert "facts" not in view["candidate"]
        return review(view, fields)

    lane = InputLane(core.provider, SimpleNamespace(live_format="json_schema"),
                     reader, SimpleNamespace(rows=[], handles={}),
                     req, True, NOW, audit, True)
    checkpoints, trace = [], dict(input_staged=True)
    confirmed = Confirmed(text=text, checkpoint=lambda: checkpoints.append(dict(trace)))

    async def run():
        async with lane.check(trace) as check:
            check.start_validated(read)
            return await lane.understand(read, check, trace, confirmed, perf_counter() + 5, source=source)

    _, decision = asyncio.run(run())
    assert calls == ["input_review_ms"]
    assert checkpoints[0].get("incomplete_bindings") == trace.get("incomplete_bindings")
    assert not decision.accepted and not decision.action
    with core.store.transaction() as db:
        Dialogue._settle_input(db, req, confirmed, decision, trace)
        db.execute("UPDATE turns SET trace=?", (json.dumps(trace, ensure_ascii=False),))
        assert not core.store.list(db, "player")
    return trace


@pytest.mark.parametrize("second_owner,expected", [
    ("我同学", {"我", "我同学"}), ("我", {"我"}),
])
def test_recovery_requires_one_fresh_vote_per_person_after_restart(tmp_path, second_owner, expected):
    core, clock = setup(tmp_path, TEXT)
    trace = turn(core, TEXT, dict(u0=FIRST, u1=SECOND, u2="question"))
    assert trace["incomplete_bindings"] == ["u0", "u1"] and trace["input_pending"]
    assert len(trace["binding_candidates"]) == 2
    assert "声学" not in json.dumps(trace, ensure_ascii=False)
    core = reopen(core, clock)
    calls = []

    async def check(job):
        calls.append(job)
        assert deferred.CHECK in job["messages"][0]["content"]
        packet = json.loads(job["messages"][-1]["content"])
        assert packet["player"] == TEXT and list(packet["source_units"]) == ["u0", "u1"]
        assert [item["subject"] for item in packet["items"].values()] == ["我", "我同学"]
        assert all("domain" not in item for item in packet["items"].values())
        return json.dumps(dict(votes=dict(f0=dict(kind="attribute", supported=True, subject="我"),
                                          f1=dict(kind="attribute", supported=True, subject=second_owner))))

    core.provider._complete = check
    assert asyncio.run(deferred.recover_one(core))
    assert len(calls) == 1
    with core.store.transaction() as db:
        records = core.store.list(db, "player")
        assert {row.binding.subject for row in records} == expected
        assert all(row.binding.literal == "声学" for row in records)
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("text,fields", [
    ("风有点凉。", dict(u0="other")),
    ("你还记得我的小名吗？", dict(u0="question")),
    ("抱歉让你等了。", dict(u0="relationship")),
])
def test_other_speech_is_not_a_memory_job(tmp_path, text, fields):
    core, _ = setup(tmp_path, text)
    trace = turn(core, text, fields)
    assert "binding_candidates" not in trace and not trace.get("input_pending")
    with core.store.transaction() as db:
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("bad", [
    dict(SECOND, subject="我"), dict(SECOND, value="乐理"), dict(SECOND, attribute="院系"), "split",
])
def test_a_partial_binding_never_skips_extraction(tmp_path, bad):
    core, _ = setup(tmp_path, TEXT)
    trace = turn(core, TEXT, dict(u0=FIRST, u1=bad, u2="question"))
    assert "binding_candidates" not in trace and trace["input_pending"]
    assert trace["incomplete_bindings"] == ["u0", "u1"]


def test_a_wider_independent_source_vote_is_not_discarded(tmp_path):
    core, _ = setup(tmp_path, TEXT)
    source = SourceScope(owner="unclear", presentation="unspecified", disclosures=["u1"]).grounded(TEXT)
    trace = turn(core, TEXT, dict(u0=FIRST, u1="other", u2="question"), source=source)
    assert trace["incomplete_bindings"] == ["u0", "u1"] and trace["input_pending"]
    assert "binding_candidates" not in trace


@pytest.mark.parametrize("broken", [
    Claim("你", "专业", "声学", "add", "", "experience"),
    Claim("我", "专业", "声学工程", "add", "", "experience"),
    Claim("我", "专业", "", "add", ""),
    Claim("我同学", "专业", "不存在的原文", "add", ""),
])
def test_invalid_addition_is_neither_a_write_nor_an_implicit_veto(tmp_path, broken):
    core, _ = setup(tmp_path, TEXT)
    trace = turn(core, TEXT, dict(u0=FIRST, u1=SECOND, u2="question"),
                 claims=[broken])
    assert trace["unlocatable_claims"] == 1
    assert trace["incomplete_bindings"] == ["u0", "u1"]
    assert not trace["claims"] and "rejected_units" not in trace
    assert len(trace["binding_candidates"]) == 2 and trace["input_pending"]


@pytest.mark.parametrize("mode,text,facts", [
    ("json_object", "我会弹扬琴。", []), ("json_schema", "一，二，三，四，五，六，七。", []),
    ("json_schema", "我会弹扬琴。", [Claim("我", "乐器", "扬琴", "add", "")._asdict()]),
    ("json_schema", "我改弹扬琴了。", [Claim("我", "乐器", "钢琴", "update", "e4")._asdict()]),
    ("json_schema", "我要更正一下。", [Claim("我", "颜色", "蓝色", "correct", "e5")._asdict()]),
    ("json_schema", "今天不出门。", [Claim("我", "饮料", "柠檬茶", "temporary", "")._asdict()]),
    ("json_schema", "去公园吗？", [Claim("我", "提议", "公园", "add", "", "proposal")._asdict()]),
])
def test_existing_formats_and_nonempty_proposals_keep_their_own_review(mode, text, facts):
    view = dict(player=text, candidate=dict(facts=facts))
    schema, packet = input_wire.inventory_view(SimpleNamespace(live_format=mode), view)
    assert schema is adjudication.InputAudit and packet is view


def test_same_value_cannot_cover_the_wrong_person():
    scope = SourceScope(owner="unclear", presentation="unspecified", disclosures=["u0", "u1"]).grounded(TEXT)
    one = Claim("我", "专业", "声学", "add", "")
    assert scope.missing([one])
    assert not scope.missing([one, one._replace(subject="我同学")])


@pytest.mark.parametrize("status,owner,recover", [
    ("misclassified", "我", True), ("misclassified", "我同学", False), ("reject", "我", False),
])
def test_domain_disagreement_requires_literal_ownership_and_never_grants(tmp_path, status, owner, recover):
    text = "我的主修是园艺。"
    fact = Claim("我", "主修", "园艺", "add", "", "experience")
    view = dict(player=text, source_units=source_units(text), candidate=dict(facts=[fact._asdict()]))
    wire, _ = input_wire.contract(adjudication.InputAudit, view,
                                  adjudication.INPUT + episodes.CONVERSATION_SPACE + input_wire.OWNER_SCOPE)
    vote = dict(status=status, owner=owner, citation="u0", direct=True, antecedent="", temporary="")
    outcome = wire(event="none", coverage=True, action=False, mind=True, f0=vote).project(view)
    assert not outcome.approved
    trace = {}
    deferred.remember_veto(trace, text, SimpleNamespace(facts=[fact]), outcome)
    assert trace.get("incomplete_bindings" if recover else "rejected_units") == ["u0"]


def test_preference_coordinates_preserve_full_value_and_reject_corruption():
    units = source_units("我更喜欢冰桂花拿铁。")
    item = coordinates.Suggestion(domain="drink", subject="我", attribute="饮品", value="冰桂花拿铁")
    row = list(item.bind(0, units["u0"]))
    assert coordinates.resolve_all([row], units)[0]["value"] == item.value
    for index, value in [(0, True), (0, 4), (1, -1), (3, 0), (5, 99), (6, 2)]:
        invalid = row.copy()
        invalid[index] = value
        assert not coordinates.resolve_all([invalid], units)
    assert not coordinates.resolve_all([row, row], units)

@pytest.mark.parametrize("action,with_sibling", [("inspect", False), ("none", True)])
def test_inventory_cannot_erase_a_foreground_binding(action, with_sibling):
    facts = [Claim("我", "专业", "提取错了", "add", "")._asdict()]
    if with_sibling:
        facts.append(Claim("我同学", "专业", "声学", "add", "")._asdict())
    view = dict(player=TEXT, candidate=dict(action=action, facts=facts))
    schema, packet = input_wire.inventory_view(SimpleNamespace(live_format="json_schema"), view)
    assert schema is adjudication.InputAudit and packet is view


def test_joined_report_cannot_be_shortened_by_inventory(tmp_path):
    text = "我登上了山顶，拍下了整片云海"
    core, _ = setup(tmp_path, text)
    scope = SourceScope(owner="player", presentation="unspecified", disclosures=["u0"],
                        continuations=[("u0", "u1", "我")]).grounded(text)
    assert scope.continuations and scope.disclosures == [text]
    facts = [Claim("我", "登上", "山顶", "add", "", "experience")._asdict()]
    view = dict(player=text, candidate=dict(facts=facts))
    schema, _ = input_wire.inventory_view(SimpleNamespace(live_format="json_schema"), view)
    assert schema is adjudication.InputAudit
    first = dict(domain="experience", subject="我", attribute="登上", value="山顶")
    trace = turn(core, text, dict(u0=first, u1="other"), source=scope)
    assert trace["incomplete_bindings"] == ["u0", "u1"]
    assert "binding_candidates" not in trace


@pytest.mark.parametrize("size", [1, 3, 6])
def test_background_review_requires_a_separate_vote_per_item(size):
    model = SimpleNamespace(live_format="json_schema")
    schema = response_format(model, deferred._vote_shape(size))["json_schema"]["schema"]
    slots = schema["$defs"][f"Votes{size}"]
    assert slots["required"] == [f"f{i}" for i in range(size)]
    assert slots["additionalProperties"] is False
