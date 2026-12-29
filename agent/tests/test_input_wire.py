"""Strict decoding must not change the domain verdict or the owner's evidence."""
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yining_agent.adjudication import InputAudit, SpeechAudit
from yining_agent.input_wire import ChangeWire, EmptyWire, OccurrenceWire, wire_for
from yining_agent.memory.facts import Claim
from yining_agent.memory.proofs import source_units
from yining_agent.occurrence_review import OccurrenceAudit
from yining_agent.structured_output import response_format
from yining_agent.version_review import ChangeAudit


BASE = dict(event="none", coverage=True, mind=True, action=False)
PREVIOUS = dict(status="replace", previous="e3", owner="我", value="风琴")
PROPERTIES = {"approved", "direct", "subjects", "temporary", "spans", "citations", "antecedents",
              "retractions", "whole_source", "continuations"}


def view(text, *facts):
    return dict(player=text, source_units=source_units(text),
                candidate=dict(action="none", facts=[fact._asdict() for fact in facts]))


def both(schema, context, **extras):
    data = {**BASE, **extras}
    wire = wire_for(schema, context)
    projected = wire.model_validate_json(json.dumps(data)).project()
    strict = schema.model_validate(projected, context=context)
    plain = schema.model_validate(data, context=context)
    assert strict == plain
    return strict


@pytest.mark.parametrize("schema,wire", [
    (InputAudit, EmptyWire), (ChangeAudit, ChangeWire), (OccurrenceAudit, OccurrenceWire),
])
def test_strict_fixed_shapes_keep_every_non_authorization_field(schema, wire):
    assert wire_for(schema, view("没有要保存的内容。")) is wire
    assert response_format(SimpleNamespace(live_format="json_object"), wire) == {"type": "json_object"}
    spec = response_format(SimpleNamespace(live_format="json_schema"), wire)["json_schema"]["schema"]
    assert spec["additionalProperties"] is False and spec["required"] == list(spec["properties"])
    expected = (schema.model_fields.keys() - PROPERTIES) | ({"approved"} if wire is EmptyWire else set())
    assert set(spec["properties"]) == expected
    for extra in ("subjects", "citations", "spans", "direct", "temporary", "retractions"):
        with pytest.raises(ValidationError, match="extra_forbidden"):
            wire.model_validate({**BASE, extra: {}})


@pytest.mark.parametrize("facts", [None, False, {}, [dict(value="木琴")]])
def test_nonempty_or_untrusted_claim_sets_keep_the_general_contract(facts):
    assert wire_for(InputAudit, {}) is None
    assert wire_for(InputAudit, dict(candidate=dict(facts=facts))) is None
    assert wire_for(SpeechAudit, view("今天过得怎么样？")) is None


def test_empty_audit_preserves_relationship_threat_and_omission_and_cannot_grant_an_index():
    text = "还有一件事没有说。"
    item = both(InputAudit, view(text), approved=[], event="betrayal", agent="player", recipient="yining",
                quote=text, target_span="一件事", threat_review=8, new_evidence=text, parent="e2",
                invitation="space", invitation_quote="没有说", coverage=False, omission="一件事")
    assert item.threat_review == 8 and item.invitation_quote == "没有说" and item.has_omission(text)
    assert not item.approved
    for invalid in (dict(approved=[0]), dict(approved=[], mind=1), {}, dict(approved=[], action="yes")):
        with pytest.raises(ValidationError):
            EmptyWire.model_validate({**BASE, **invalid})


@pytest.mark.parametrize("patch", [{}, {"previous": "e4"}, {"owner": "搭档"}, {"value": "钢琴"},
                                   {"status": "decline"}])
def test_change_retains_exact_predecessor_binding(patch):
    context = view("我现在最喜欢的乐器是风琴。", Claim("我", "乐器", "风琴", "update", "e3"))
    assert both(ChangeAudit, context, change={**PREVIOUS, **patch}).approved == ([] if patch else [0])
    assert not both(ChangeAudit, context, change=PREVIOUS, coverage=False).approved
    assert not both(ChangeAudit, context, change=PREVIOUS, action=True).approved
    assert not both(ChangeAudit, context, change=PREVIOUS, omission="乐器").approved


@pytest.mark.parametrize("decision,lead,detail,expected", [
    ("player_report", "u0", "u1", [0, 1]), ("player_report", "u1", "u0", []), ("reject", "u0", "u1", []),
])
def test_occurrence_cannot_assign_both_clauses_by_field_order(decision, lead, detail, expected):
    context = view("我参加了纸艺班，做了三张花笺。",
                   Claim("我", "课程", "纸艺班", "add", "", "experience"),
                   Claim("我", "手工", "三张花笺", "add", "", "experience"))
    vote = dict(occurrence=decision, lead=lead, detail=detail)
    assert both(OccurrenceAudit, context, **vote).approved == expected
    assert not both(OccurrenceAudit, context, **vote, action=True).approved
    assert not both(OccurrenceAudit, context, **vote, coverage=False).approved
