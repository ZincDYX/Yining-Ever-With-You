"""Rewriting a follow-up must preserve the available antecedent, not invent one."""
from copy import deepcopy

import pytest

from yining_agent import perspective
from yining_agent.resolution import EvidenceScope


def thread():
    return {
        "e1": dict(event="promise", status="closed", order=1, day=1, source="我答應還相機。"),
        "e2": dict(event="breach", status="acknowledged", order=2, day=2,
                   source="我把相機摔壞了。", parents=["e1"]),
        "e3": dict(event="apology", status="observed", order=3, day=3,
                   source="那件事我很抱歉。", parents=["e2"]),
        "e4": dict(event="breach", status="unresolved", order=4, day=3, source="我遲到了。"),
    }


def correction(scope):
    packet = dict(evidence=scope.repair(["e3"]), scene=dict(source="text"),
                  objective=dict(period="current"))
    perspective.focus_recall(packet, scope.required)
    return packet


def test_single_followup_keeps_its_source_before_repair_pruning():
    evidence = thread()
    original = deepcopy(evidence)
    scope = EvidenceScope(evidence, frozenset({"e3"}), frozenset(), False)
    packet = correction(scope)
    assert set(packet["evidence"]) == {"e2", "e3"}
    assert packet["objective"]["chosen"] == ["e3"]
    first, narrowed = perspective.views(evidence), perspective.views(packet["evidence"])
    expected = {"ref": "e2", "玩家原話": evidence["e2"]["source"]}
    assert first["e3"]["linked_origin"] == narrowed["e3"]["linked_origin"] == expected
    assert "linked_origin" not in narrowed["e2"]
    assert evidence == original


@pytest.mark.parametrize("key,change", [
    ("e3", {"parents": ["e1", "e2"]}), ("e3", {"parents": []}), ("e3", {"parents": ["e3"]}),
    ("e3", {"parents": ["e4"]}), ("e3", {"parents": ["missing"]}), ("e3", {"parents": None}),
    ("e3", {"source": ""}), ("e2", {"source": " "}), ("e2", {"source": None}),
    ("e2", {"day": 4}), ("e2", {"order": 3}), ("e2", {"order": None}),
    ("e2", {"status": "retracted"}), ("e2", {"status": "superseded"}),
    ("e3", {"status": "retracted"}), ("e2", {"event": ""}),
])
def test_unverified_or_ineligible_links_cannot_expand_the_window(key, change):
    evidence = thread()
    evidence[key].update(change)
    scope = EvidenceScope(evidence, frozenset({"e3"}), frozenset(), False)
    assert set(correction(scope)["evidence"]) == {"e3"}
    assert "linked_origin" not in perspective.views(evidence)["e3"]


def test_filtered_parent_cannot_be_recovered_from_an_earlier_projection():
    evidence = thread()
    cached = perspective.views(evidence)["e3"]["linked_origin"]
    del evidence["e2"]
    scope = EvidenceScope(evidence, frozenset({"e3"}), frozenset({"e2"}), False)
    assert set(correction(scope)["evidence"]) == {"e3"}
    assert "linked_origin" not in perspective.views(evidence)["e3"]
    evidence["e3"]["linked_origin"] = cached
    assert "linked_origin" not in perspective.views(evidence)["e3"]
    assert EvidenceScope(evidence, frozenset(), frozenset(), True).repair(["e3"]) == {}
