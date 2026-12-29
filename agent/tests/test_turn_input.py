"""A retained interpretation may outlive a cancelled performance."""

from types import SimpleNamespace

import pytest

from yining_agent.memory.models import Perspective
from yining_agent.semantic import Decision
from yining_agent.turn_input import Confirmed


@pytest.mark.parametrize(("proposed", "retained"), [
    ("pursue", "defer"), ("defer", "defer"), ("propose", "propose"), ("none", "none"),
])
def test_checkpoint_observes_input_without_future_actions(proposed, retained):
    state = Perspective(relevance=.7, certainty=.5, valence=.2, agency=.6, coping=.3,
                        intensity=.8, threat=0, reserve=.5, belief="", goal="", open_question="",
                        page_choice="none", date=3, progress=proposed)
    record = object()
    directory = SimpleNamespace(handles={"e1": record})
    decision = Decision(mind=state, direction={"gesture": "nod"}, links=("e1",),
                        preview=(object(),), event="care", action=object())
    snapshots = []
    saved = Confirmed(text="private", checkpoint=lambda: snapshots.append((saved.decision, saved.evidence)))
    saved.retain(directory, decision)

    assert "private" not in repr(saved)
    assert snapshots == [(saved.decision, (record,))]
    snapshot = saved.decision
    assert snapshot.event == "care"
    assert snapshot.mind.progress == retained and decision.mind.progress == proposed
    assert snapshot.direction is snapshot.preview is snapshot.action is None
    assert not snapshot.links and decision.links
    directory.handles.clear()
    decision.event = None
    assert snapshot.event == "care" and saved.evidence == (record,)


def test_optional_checkpoint_failure_preserves_verified_input():
    def unavailable():
        raise OSError("storage failure")

    saved = Confirmed(checkpoint=unavailable)
    with pytest.raises(OSError, match="storage failure"):
        saved.retain(SimpleNamespace(handles={}), Decision(event="apology", parent="prior"))
    assert saved.decision.event == "apology"
    assert saved.decision.parent == "prior"
