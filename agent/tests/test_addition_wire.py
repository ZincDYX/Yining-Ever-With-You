"""Structured approvals stay tied to a specific candidate and its original source unit."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from test_deferred_review import setup
from test_input_journal import request
from yining_agent import adjudication, deferred, episode_flow, input_wire
from yining_agent.adjudication import InputAudit
from yining_agent.memory import journal
from yining_agent.memory.facts import Claim, addition_eligible
from yining_agent.memory.proofs import experience_excerpt, source_units, support
from yining_agent.memory.subjects import OWNER_SCOPE
from yining_agent.structured_output import response_format


BASE = dict(event="none", coverage=True, mind=True, action=False)
TEXT = "我弟弟學的是陶藝，我學的是編織。"
SELF = Claim("我", "課程", "編織", "add", "")
OTHER = Claim("我弟弟", "課程", "陶藝", "add", "")


def view(text=TEXT, claims=(SELF, OTHER)):
    return dict(player=text, source_units=source_units(text),
                candidate=dict(facts=[claim._asdict() for claim in claims]))


def vote(owner, citation, **changes):
    return {**dict(owner=owner, citation=citation, status="add", direct=owner == "我",
                   temporary="", antecedent=""), **changes}


def review(context, **votes):
    wire = input_wire.wire_for(InputAudit, context)
    fields = wire.model_validate({**BASE, **votes}).project(context)
    return InputAudit.model_validate(fields, context=context)


@pytest.mark.parametrize("count", range(1, 6))
def test_only_the_requested_indices_exist_and_no_missing_metadata_can_grant(count):
    context = view(claims=(SELF,) * count)
    wire = input_wire.wire_for(InputAudit, context)
    spec = response_format(SimpleNamespace(live_format="json_schema"), wire)["json_schema"]["schema"]
    assert "approved" not in spec["properties"] and spec["additionalProperties"] is False
    assert spec["required"][-count:] == [f"f{i}" for i in range(count)]
    assert TEXT not in json.dumps(spec, ensure_ascii=False)
    complete = {f"f{i}": vote("我", "u1") for i in range(count)}
    for key in ("direct", "owner", "status", "citation", "antecedent", "temporary"):
        missing = dict(complete["f0"])
        missing.pop(key)
        with pytest.raises(ValidationError):
            review(context, **{**complete, "f0": missing})
    for bad in (dict(approved=[0]), {f"f{count}": complete["f0"]}, {"f0": vote("我", "u1", direct=1)}):
        with pytest.raises(ValidationError):
            review(context, **{**complete, **bad})


@pytest.mark.parametrize("strict", [True, False])
def test_audit_contract_preserves_reversed_source_order(strict):
    seen = []

    async def complete(job):
        seen.append(job)
        if strict:
            return json.dumps(dict(**BASE, f1=vote("我弟弟", "u0"), f0=vote("我", "u1")))
        return json.dumps(dict(**BASE, approved=[0, 1], direct=[0], subjects={"0": "我", "1": "我弟弟"},
                               citations={"0": "u1", "1": "u0"}))

    judge = SimpleNamespace(model="fixture", limit_field="max_tokens", effort="", _complete=complete,
                            live_format="json_schema" if strict else "json_object")
    verdict = asyncio.run(episode_flow.audit(judge, adjudication.INPUT + OWNER_SCOPE, view(), InputAudit,
                                            {}, "input_review_ms"))
    assert len(seen) == 1
    prompt = seen[0]["messages"][0]["content"]
    assert OWNER_SCOPE in prompt and adjudication.INPUT_POLICY in prompt
    assert (adjudication.INDEXED_CLAIMS in prompt) != strict
    assert (input_wire.ADDITIONS in prompt) == strict
    assert verdict.approved == [0, 1] and verdict.direct == [0]
    assert verdict.citations == {"0": "u1", "1": "u0"}
    assert all(support(i, claim, [SELF, OTHER], verdict, TEXT).verified for i, claim in enumerate([SELF, OTHER]))


@pytest.mark.parametrize("change", [dict(status="reject"), dict(owner=""), dict(citation="u7"),
                                   dict(antecedent="u9"), dict(direct=False), dict(status="temporary")])
def test_rejection_or_unlocatable_vote_cannot_borrow_a_sibling(change):
    verdict = review(view(), f0={**vote("我", "u1"), **change}, f1=vote("我弟弟", "u0"))
    assert verdict.approved == [1] and not verdict.direct
    assert verdict.citations == {"1": "u0"} and verdict.subjects == {"1": "我弟弟"}
    assert support(1, OTHER, [SELF, OTHER], verdict, TEXT).verified


def test_projection_never_moves_a_vote_to_a_better_matching_clause():
    verdict = review(view(), f0=vote("我", "u0"), f1=vote("我弟弟", "u1"))
    assert not support(0, SELF, [SELF, OTHER], verdict, TEXT).verified
    assert not support(1, OTHER, [SELF, OTHER], verdict, TEXT).verified


def test_antecedent_and_duration_stay_bound_to_an_original_clause():
    text = "我學的是編織，也喜歡陶藝。"
    claims = [SELF, Claim("我", "興趣", "陶藝", "add", "")]
    verdict = review(view(text, claims), f0=vote("我", "u0"), f1=vote("我", "u1", antecedent="u0"))
    assert verdict.antecedents == {"1": "u0"}
    assert support(1, claims[1], claims, verdict, text).verified
    text = "我今天只喝水，我弟弟明天只喝水。"
    context = view(text, [Claim("我", "飲品", "水", "add", "", "drink")])
    for quote, expected in [("今天只喝水", [0]), ("明天只喝水", []), ("水", []), ("最近只喝水", [])]:
        result = review(context, f0=vote("我", "u0", status="temporary", temporary=quote))
        assert result.approved == expected
        assert result.temporary == ({"0": quote} if expected else {})


def test_other_claim_types_and_recovery_prompts_keep_their_own_contract():
    assert addition_eligible(SELF)
    for change in (dict(operation="update"), dict(operation="correct"), dict(operation="temporary"), dict(previous="e1")):
        assert not addition_eligible(SELF._replace(**change))
        assert input_wire.wire_for(InputAudit, view(claims=[SELF._replace(**change)])) is None
    for units in ({}, {"u0": TEXT}):
        assert input_wire.wire_for(InputAudit, dict(view(), source_units=units)) is None
    message = adjudication.INPUT + "special recovery instructions" + OWNER_SCOPE
    assert input_wire.contract(InputAudit, view(), message) == (None, message)


def test_mixed_domains_use_fixed_coordinates_but_not_the_short_schedule():
    text = "我上周参加了剪纸比赛，我同桌修的是艺术史。下周一起去看版画展吗？"
    claims = [Claim("我", "邀请", "版画展", "add", "", "proposal"),
              Claim("我同桌", "课程", "艺术史", "add", ""),
              Claim("我", "比赛", "剪纸比赛", "add", "", "experience")]
    context = view(text, claims)
    wire, prompt = input_wire.contract(InputAudit, context, adjudication.INPUT + OWNER_SCOPE)
    assert wire is not None and "experience" in prompt and "proposal" in prompt
    assert [addition_eligible(c) for c in claims] == [False, True, False]
    result = review(context, f0=vote("我", "u2"), f1=vote("我同桌", "u1"), f2=vote("我", "u0"))
    assert result.approved == [0, 1, 2] and result.direct == [0, 2]
    for index in (0, 2):
        proof = support(index, claims[index], claims, result, text)
        assert experience_excerpt(index, claims, proof, result, text) == context["source_units"][f"u{2 - index}"]
    broken = review(context, f0=vote("我", "u2", direct=False), f1=vote("我同桌", "u1"),
                    f2=vote("我", "u0", antecedent="u1"))
    assert broken.approved == [1]


@pytest.mark.parametrize("literal", ["布偶", "围裙", "布偶，做了围裙"])
def test_potential_report_continuation_keeps_its_own_authority(literal):
    text = "我剪了布偶，做了围裙。"
    claim = Claim("我", "手工", literal, "add", "", "experience")
    context = view(text, [claim])
    assert input_wire.contract(InputAudit, context, adjudication.INPUT) == (None, adjudication.INPUT)


@pytest.mark.parametrize("bad", [dict(owner=""), dict(direct=True), dict(citation="u8"), dict(antecedent="u9")])
def test_broken_addition_requires_independent_owner_check_even_when_values_match(tmp_path, bad):
    text = "我同学选修的是摄影，我队友也选了摄影。"
    claims = [Claim(who, "选修课", "摄影", "add", "") for who in ("我队友", "我同学")]
    verdict = review(view(text, claims), f0={**vote("我队友", "u1"), **bad},
                     f1=vote("", "", status="reject"))
    assert not verdict.approved
    assert "_addition_failures" not in verdict.model_dump()
    with pytest.raises(ValidationError):
        InputAudit.model_validate({**BASE, "approved": [], "_addition_failures": {1: "incomplete"}})
    trace = dict(claims=["unconfirmed", "unconfirmed"])
    deferred.remember_veto(trace, text, SimpleNamespace(facts=claims), verdict.model_copy())
    assert trace["incomplete_bindings"] == ["u1"]
    assert trace["rejected_units"] == ["u0"]
    core, _ = setup(tmp_path, text)
    req = request()
    req.input.text = text
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert journal.restrict_pending(db, req, trace)
        db.execute("UPDATE turns SET trace=?", (json.dumps(trace),))

    async def independent_review(job):
        packet = json.loads(job["messages"][-1]["content"])
        assert list(packet["source_units"]) == ["u1"]
        if "items" not in packet:
            return json.dumps(dict(items=[
                dict(units=[unit], subject=owner, domain="attribute", attribute="选修课", value="摄影")
                for unit, owner in (("u0", "我同学"), ("u1", "我队友"))]))
        assert [item["subject"] for item in packet["items"].values()] == ["我队友"]
        return json.dumps(dict(votes={"f0": dict(kind="attribute", supported=True, subject="我队友")}))

    core.provider._complete = independent_review
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        row, = core.store.list(db, "player")
        assert row.binding.subject == "我队友" and row.binding.literal == "摄影"
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("bad", [dict(status="reject"), dict(status="temporary"),
                                 dict(status="temporary", temporary="下个月"), dict(temporary="仅今天")])
def test_a_refusal_or_broken_limit_cannot_be_recovered_as_permanent(tmp_path, bad):
    text = "我今天选修的是陶艺。"
    claims = [Claim("我", "选修课", "陶艺", "add", "")]
    verdict = review(view(text, claims), f0=vote("我", "u0", **bad))
    assert not verdict.approved
    trace = dict(claims=["unconfirmed"])
    deferred.remember_veto(trace, text, SimpleNamespace(facts=claims), verdict)
    assert trace["rejected_units"] == ["u0"] and not trace.get("incomplete_bindings")
    core, _ = setup(tmp_path, text)
    req = request()
    req.input.text = text
    with core.store.transaction() as db:
        assert not journal.restrict_pending(db, req, trace)
