import json

import pytest
from pydantic import ValidationError

from yining_agent.contracts import PERSONA, ROOT, Character, TurnRequest


def test_persona():
    assert PERSONA.identity.age is None and PERSONA.language.locale == "zh-TW"
    assert PERSONA.identity.name == "沈以寧"
    data = PERSONA.model_dump()
    data["identity"]["age"] = 12
    with pytest.raises(ValidationError):
        Character(**data)


def test_shared_fixture():
    data = json.loads((ROOT / "protocols/turn.json").read_bytes())
    assert TurnRequest(**data).world.objects[0].id == "tea_oolong"
    data["world"]["objects"] *= 2
    with pytest.raises(ValidationError):
        TurnRequest(**data)
