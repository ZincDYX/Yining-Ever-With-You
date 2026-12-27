"""Decision context assembled from simulated turns, real SQLite and API receipts."""
import json
from datetime import timedelta

import pytest

from test_api import feedback
from test_episodes import app, ask, command
from test_initiative_continuity import observe
from test_live import body
from yining_agent.contracts import TurnRequest


def context(c, m, day=1):
    trace, _, _ = observe(c, m, day=day)
    assert not trace["error"]
    step = m.actor_input["continuity"]["next_step"]
    assert step == m.packet["continuity"]["next_step"]
    return step


@pytest.mark.parametrize("later", [True, False])
def test_prior_offer_requires_delivery_and_remaps_changed_handles_across_restart(tmp_path, later):
    path = tmp_path / "invite.db"
    with app(path) as (c, m):
        ask(c, m, "我喜歡喝紅茶。", facts=[["我", "飲料", "紅茶", "add", "", "drink"]])
        text = "想不想一起喝紅茶？"
        trace, frames, req = observe(c, m, move="offer", spoken=text, refs=["e0"],
                                     grounded="memory", receipt=True)
        assert not trace["error"] and frames[-1]["memory_refs"]
        window, _ = c.app.state.core.dialogue.working.view(TurnRequest(**req))
        assert "session_contact" not in {**window}
        assert frames[-1]["memory_refs"][0] not in json.dumps(window)
        if later:
            ask(c, m, "我弟弟的小名是阿傑。", facts=[["弟弟", "小名", "阿傑", "add", ""]], who="other")
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        step = context(c, m, day=2)
        last, records = step["last_contact"], m.actor_input["evidence"]
        assert last["said"] == text and last["delivery"] == "delivered" and last["day"] == 1
        assert last["move"] == "offer" and last["later_input"] == ("text" if later else "none")
        assert records[last["refs"][0]]["value"] == "紅茶"
        assert step["threads"]["recently_used"] == last["refs"]
        assert "player" not in step["threads"]["alternatives"]
        assert [records[k]["value"] for k in last["later_refs"]] == (["阿傑"] if later else [])
        for key in [req["turn_id"], *frames[-1]["memory_refs"]]:
            assert key not in json.dumps(step, ensure_ascii=False)


@pytest.mark.parametrize("characters", [None, 0, 3])
def test_draft_never_becomes_heard_on_timeout_cut_or_restart(tmp_path, characters):
    path = tmp_path / "cut.db"
    with app(path) as (c, m):
        line = "下次還想來嗎？"
        _, _, req = observe(c, m, move="offer", spoken=line)
        if characters is not None:
            ack = dict(profile_id="case", session_id="session", turn_id=req["turn_id"],
                       complete=False, characters=characters)
            assert c.post("/v1/presentation", json=ack).json()["accepted"]
        contact = context(c, m)["last_contact"]
        assert contact["delivery"] == ("pending" if characters is None else "interrupted")
        assert contact["said"] == line[:characters or 0]
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        assert not context(c, m, day=2)["last_contact"]


def test_unresolved_event_keeps_its_own_appraisal_while_owner_threads_remain_distinct(tmp_path):
    path = tmp_path / "motives.db"
    with app(path) as (c, m):
        ask(c, m, "我在跟別人交往。", event="betrayal", spoken="我想整理一下。",
            plan=["propose", "", "談談我們之間的界線", "下次見面", 2])
        ask(c, m, "我最喜歡喝烏龍茶。", facts=[["我", "飲品", "烏龍茶", "add", "", "drink"]])
        ask(c, m, "姊姊的貓叫春捲。", who="other", facts=[["姊姊", "貓名", "春捲", "add", ""]])
        assert not context(c, m)["threads"]["due"]
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        step = context(c, m, day=2)
        then = step["tension"]["then"]
        assert m.actor_input["evidence"][then["ref"]]["event"] == "betrayal"
        assert then["ref"] in step["threads"]["open"]
        assert step["threads"]["due"] == ["g0"]
        assert step["tension"]["trust"] == m.actor_input["state"]["relationship"]["trust"]
        choices = step["threads"]["alternatives"]
        assert m.actor_input["evidence"][choices["others"][0]]["value"] == "春捲"
        assert m.actor_input["evidence"][choices["player"][0]]["value"] == "烏龍茶"


@pytest.mark.parametrize("status", ["succeeded", "failed"])
def test_only_observed_shared_action_is_a_shared_topic(status):
    with app() as (c, m):
        _, frames, req = ask(c, m, "我們一起看看第一本書。", action="inspect", target="book_01",
                             spoken="我也想看看。")
        result = feedback(frames[-1], status=status)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        assert c.post("/v1/actions/results", json=result).json()["status"] == status
        topics = context(c, m)["threads"]["alternatives"]
        assert bool(topics.get("shared")) == (status == "succeeded")


@pytest.mark.parametrize("status", ["succeeded", "failed"])
def test_spoken_invitation_can_finish_before_its_separate_action_receipt(tmp_path, status):
    path = tmp_path / "receipts.db"
    with app(path) as (c, m):
        text = "要不要一起翻翻？"
        _, frames, req = observe(c, m, move="offer", spoken=text, receipt=True,
                                 action="inspect", target="book_01")
        result = feedback(frames[-1], status=status)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        c.post("/v1/actions/results", json=result).raise_for_status()
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        view = context(c, m, day=2)
        assert view["last_contact"]["said"] == text
        assert view["last_contact"]["outcomes"] == [dict(action="inspect", target="book_01", status=status)]
        assert bool(view["threads"]["alternatives"].get("shared")) == (status == "succeeded")


def test_cancelled_execution_is_reconsidered_next_visit_without_faking_a_receipt(tmp_path):
    path = tmp_path / "interrupted.db"
    with app(path) as (c, m):
        ask(c, m, "待會一起看第一本書吧。", plan=["propose", "", "看第一本書", "有空", 1],
            update={"plan_execution": "inspect@book_01"})
        _, frames, req = ask(c, m, "現在就翻開第一本。", plan=["pursue", "g0", "", "", 1],
                             task="g0", action="inspect", target="book_01", spoken="那一起看吧。")
        result = feedback(frames[-1], status="accepted")
        session = dict(profile_id=req["profile_id"], session_id=req["session_id"])
        result.update(session)
        c.post("/v1/actions/results", json=result).raise_for_status()
        url = f"/v1/turns/{req['turn_id']}/cancel"
        assert c.post(url, json=session).json()["cancelled"]
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        threads = context(c, m, day=2)["threads"]
        assert threads["attempts"] == {"g0": "interrupted"} and threads["due"] == ["g0"]
        assert not threads["alternatives"].get("shared")


@pytest.mark.parametrize("notes,mode", [(False, "FullSystem"), (True, "NoMemory")])
def test_prior_approaches_do_not_cross_consent_or_memory_mode(tmp_path, notes, mode):
    path = tmp_path / "private.db"
    with app(path) as (c, m):
        observe(c, m, move="offer", spoken="想換個位置嗎？", receipt=True)
        command(c, 1, "end")
    with app(path, 2, notes=notes, mode=mode) as (c, m):
        if mode == "NoMemory":
            request = body()
            request.update(date_number=2, input=dict(source="ambient", text="…"))
            result = c.post("/v1/turns", json=request)
            assert result.status_code == 409 and result.json()["detail"] == "ambient_requires_live_date"
            assert not m.requests
        else:
            assert context(c, m, day=2) == {}


@pytest.mark.parametrize("change", ["delete", "correct", "expire", "supersede"])
def test_revoked_or_outdated_topics_do_not_reappear_in_contact_history(tmp_path, change):
    path = tmp_path / "retired.db"
    with app(path) as (c, m):
        operation = "temporary" if change == "expire" else "add"
        ask(c, m, "我今天想喝紅茶。" if change == "expire" else "我喜歡喝紅茶。",
            facts=[["我", "飲料", "紅茶", operation, "", "drink"]])
        _, frames, _ = observe(c, m, move="offer", spoken="要不要喝點紅茶？", refs=["e0"],
                               grounded="memory", receipt=True)
        key = frames[-1]["memory_refs"][0]
        url = f"/v1/memories/{key}?profile_id=case"
        if change == "delete":
            c.delete(url).raise_for_status()
        elif change == "correct":
            c.patch(url, json=dict(value="烏龍茶")).raise_for_status()
        elif change == "supersede":
            trace, _, _ = ask(c, m, "現在我喜歡喝烏龍茶。", spoken="好喔。",
                              facts=[["我", "飲料", "烏龍茶", "update", "e0", "drink"]])
            assert trace["fact_results"] == ["UPDATE"]
        else:
            store = c.app.state.core.store
            future = store.now() + timedelta(days=2)
            store.clock = lambda: future
            with store.transaction() as db:
                assert store.expire(db, "case") > 0
        assert not context(c, m)["last_contact"]
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        assert not context(c, m, day=2)["last_contact"]
