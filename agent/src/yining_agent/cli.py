"""Run a local text companion against a separate simulated room."""

import asyncio
from uuid import uuid4

from .contracts import ROOT, ActionResult, TurnRequest
from .coordinator import Coordinator
from .memory import MemoryStore
from .providers import configured_provider


async def chat():
    store = MemoryStore(ROOT / "runtime/cli.sqlite3")
    core = Coordinator(store, configured_provider(), "FullSystem", "mock_world")
    req = TurnRequest.model_validate_json((ROOT / "protocols/turn.json").read_bytes())
    req.session_id = uuid4().hex
    print("MockWorld /", core.provider.name, "  /quit  /list  /clear")
    while True:
        try:
            line = input("> ").strip()
        except EOFError:
            break
        if line == "/quit":
            break
        if not line:
            continue
        if line in ("/list", "/clear"):
            with store.transaction() as db:
                if line == "/clear" and input("輸入 YES 清除測試存檔 > ") == "YES":
                    store.reset(db, req.profile_id)
                    core.dialogue.forget(req.profile_id)
                    db.execute("DELETE FROM turns WHERE profile=?", (req.profile_id,))
                for item in store.list(db, req.profile_id):
                    print(item.created_at, item.source_kind, item.content)
            continue
        req.turn_id, req.request_id = uuid4().hex, uuid4().hex
        req.input.text = line
        plan = await core.turn(TurnRequest.model_validate(req.model_dump()))
        print(plan.provider, plan.speech_before)
        for a in plan.actions:
            obj = next(o for o in req.world.objects if o.id == a.target_id)
            if a.type == "toggle":
                obj.active = not obj.active
                req.world.revision += 1
            result = ActionResult(protocol_version="1.0", profile_id=req.profile_id,
                                  session_id=req.session_id, turn_id=req.turn_id,
                                  plan_id=plan.plan_id, action_id=a.action_id, duration_ms=0,
                                  world_revision=req.world.revision, status="succeeded",
                                  observed_events=[dict(event_id=uuid4().hex, actor="yining",
                                                        action=a.type, target_id=a.target_id,
                                                        participants=["player", "yining"], active=obj.active)])
            print("[MockWorld]", a.type, a.target_id, core.result(result).speech_after)


if __name__ == "__main__":
    asyncio.run(chat())
