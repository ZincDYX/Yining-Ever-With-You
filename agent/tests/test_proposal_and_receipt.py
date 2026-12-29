"""Contract and evidence-only accounting across real repository projections."""
import pytest

from test_episodes import app, ask
from yining_agent import adjudication, semantic
from yining_agent.dialogue import input_receipt


def test_event_names_are_unambiguous_in_structured_reviews():
    spec = adjudication.Observation.model_json_schema()
    names = spec["properties"]["event"]["enum"]
    assert {"romantic_infidelity", "breach", "room_recall"} <= set(names)
    assert not {"betrayal", "recall"} & set(names)


@pytest.mark.parametrize(("wire", "stored"), [
    ("romantic_infidelity", "betrayal"), ("betrayal", "betrayal"), ("breach", "breach"),
    ("room_recall", "recall"), ("room_mistake", "mistake"), ("none", "none"),
])
def test_stored_event_codes_stay_compatible(wire, stored):
    assert adjudication.Observation(event=wire).event == stored


def test_receipt_contract_counts_writes_not_attempts():
    decision = semantic.Decision(outcomes=("NO_OP", "CONSENT", "CLARIFY", "CORRECT", "ADD", "UPDATE"),
                                 event="promise", reflection_recorded=True)
    receipt = input_receipt(decision, {"input_staged": True}, "FullSystem")
    assert receipt == dict(staged=True, attempted=6, written=3, unchanged=1, rejected=2,
                           unresolved=True, event_authorized=True, event_recorded=False,
                           affect_recorded=True, disputed=False)
    assert input_receipt(decision, {}, "NoMemory")["written"] == 0
    assert not input_receipt(semantic.Decision(), {"claims": ["relationship", "merged"]}, "FullSystem")["unresolved"]


def test_appraisal_alone_is_not_a_fact_write():
    with app() as (client, model):
        trace, _, _ = ask(client, model, "今天心情不错，想吹一会儿风。", spoken="那我陪你坐一会儿。")
        receipt = trace["input_receipt"]
        assert receipt["affect_recorded"] and not receipt["event_recorded"]
        assert receipt["attempted"] == receipt["written"] == 0
