"""Write validated JSON Schema for C# integrators, or fail on drift with --check."""

import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "agent/src"))

from yining_agent import contracts as c
from yining_agent.save_library import SaveList, SelectedSave, OpenSave
from yining_agent.story import DateSettings, StoryBook, DateCommand, DateView, Heard
from yining_agent.semantic import AttributionEdit, Interpretation, Reaction, Recommendation, Verdict

schemas = [c.Presentation, c.TurnRequest, c.TurnPlan, c.ActionResult, c.Receipt, c.Proposal, c.ASRResult,
           c.SpeechRequest, c.SpeechPlaybackEvent, c.Character, c.Scenario, c.Behavior,
           c.Catalog, c.ActionSettings, DateSettings, StoryBook, DateCommand, DateView, Heard,
           SaveList, SelectedSave, OpenSave, Interpretation, Reaction, Recommendation, Verdict, AttributionEdit]
if (root / "agent/src/yining_agent/memory/__init__.py").exists():
    from yining_agent.memory import MemoryPolicy, MemoryRecord
    from yining_agent.psychology.snapshots import Snapshot
    schemas.extend([MemoryPolicy, MemoryRecord, Snapshot])
if (root / "agent/src/yining_agent/psychology/__init__.py").exists():
    from yining_agent.psychology import PsychologyConfig
    from yining_agent.psychology.insight import Insight
    schemas.extend([PsychologyConfig, Insight])

for schema in schemas:
    target = root / "protocols" / (schema.__name__ + ".schema.json")
    data = {"$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "urn:yining:1.0:" + schema.__name__, **schema.model_json_schema()}
    output = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if "--check" in sys.argv:
        if target.read_text(encoding="utf-8") != output:
            raise SystemExit("Schema drift: " + target.name)
    else:
        target.write_text(output, encoding="utf-8", newline="\n")
print(f"Validated {len(schemas)} contracts")
