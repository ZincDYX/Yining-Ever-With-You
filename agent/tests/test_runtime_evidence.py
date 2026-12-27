"""The provider and room are fixtures. Runtime, HTTP, SQLite and receipt handling are real."""
from datetime import timedelta

import pytest

from test_api import feedback
from test_episodes import app, ask, command, memories
from yining_agent.memory.context import diverse_chains
from yining_agent.memory.ledger import at


@pytest.mark.parametrize("owner,field,value", [
    ("我", "展品代號", "遠岫"), ("鄰居小時", "車色", "靛藍"), ("社長曉文", "小隊名", "魚骨"),
])
def test_per_claim_verbatim_source_can_rescue_an_uncertain_bundle(owner, field, value):
    with app() as (client, model):
        proof = f"{owner}的{field}是{value}"
        model.secondary = {"spans": {"0": proof}}
        trace, _, _ = ask(client, model, proof + "，之後再跟你說其他事。",
                          facts=[(owner, field, value, "add", "")], update={"confidence": .85})
        assert trace["fact_results"] == ["ADD"]
        assert next(x for x in memories(client) if x["binding"])["entry"]["value"] == value


@pytest.mark.parametrize("spans", [{}, {"0": "教練小喬養了白貓"}, {"0": "學長小喬收養鸚鵡"}])
def test_even_approved_sibling_cannot_be_assigned_another_owners_literal(spans):
    with app() as (client, model):
        model.secondary = {"spans": spans}
        trace, _, _ = ask(client, model, "教練小喬養了白貓，學長小喬收養鸚鵡。", who="other",
                          facts=[("教練小喬", "寵物", "鸚鵡", "add", ""),
                                 ("學長小喬", "寵物", "鸚鵡", "add", "")])
        assert trace["claims"] == ["unbound", "confirmed"]
        assert [m["binding"]["subject"] for m in memories(client) if m["binding"]] == ["學長小喬"]


@pytest.mark.parametrize("owner,other,value", [
    ("學長阿宏", "學弟阿宏", "紫蘇"), ("領隊小呈", "室友禾禾", "青梅"),
])
@pytest.mark.parametrize("whole", [True, False])
def test_missing_second_candidate_cannot_extend_a_subject_to_another_clause(owner, other, value, whole):
    text = f"{owner}喜歡桂花，{other}喜歡{value}。"
    with app() as (client, model):
        model.secondary = dict(subjects={"0": owner}, spans={"0": text} if whole else {})
        trace, _, _ = ask(client, model, text, who="other",
                          facts=[(owner, "香味", value, "add", "")])
        assert trace["claims"] == ["unbound"]
        assert not any(m["binding"] for m in memories(client))


@pytest.mark.parametrize("presented", [True, False])
def test_actor_sees_only_confirmed_recent_delivery(presented):
    with app() as (client, model):
        ask(client, model, "最近課多嗎？", receipt=presented, spoken="這星期還好。")
        ask(client, model, "我先坐一下。", spoken="嗯，那我挪一點。")
        assert model.actor_input.get("recent_delivery", []) == (["soft"] if presented else [])


@pytest.mark.parametrize("source", ["gaze", "point"])
@pytest.mark.parametrize("target,age,action,authorized,reachable,ok", [
    ("book_01", 0, "inspect", True, True, True),
    ("lamp_01", 0, "look_at", True, True, True),
    ("book_02", 0, "point_at", True, True, False),
    ("book_01", 60, "inspect", True, True, False),
    ("lamp_01", 0, "lamp_on", True, True, False),
    ("book_01", 0, "inspect", False, True, False),
    ("book_01", 0, "inspect", True, False, False),
])
def test_joint_attention_uses_visible_fresh_focus_not_verbal_confidence(
        source, target, age, action, authorized, reachable, ok):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from yining_agent.episodes import focused_action

    now = datetime.now(timezone.utc)
    focus = "lamp_01" if target == "lamp_01" else "book_01"
    obj = SimpleNamespace(id=focus, visible=True, state="available", actions=[action],
                          reachable=reachable, position=(1, 0, 0))
    world = SimpleNamespace(pointed_at=now - timedelta(seconds=age), pointed_object_id=focus,
                            character_position=(0, 0, 0), capabilities=[action], objects=[obj])
    req = SimpleNamespace(input=SimpleNamespace(source=source), world=world)
    read = SimpleNamespace(action=action, target=target, confidence=.42)
    intent = focused_action(req, read, SimpleNamespace(action=authorized), now)
    assert bool(intent) == ok
    if ok:
        assert (intent.type, intent.target_id) == (action, focus)


def test_a_single_owner_does_not_lose_all_facts_on_bad_proof():
    with app() as (client, model):
        model.secondary = dict(spans={"0": "我在做皮雕", "1": "我在做皮雕"})
        trace, _, _ = ask(client, model, "我在做皮雕。我喜歡攀岩。", update={"confidence": .84},
                          facts=[("我", "手作", "皮雕", "add", ""), ("我", "運動", "攀岩", "add", "")])
        assert trace["fact_results"] == ["ADD"]
        assert [x["entry"]["value"] for x in memories(client) if x["binding"]] == ["皮雕"]


def test_temporary_override_isolated_from_long_term_versions_and_editor(tmp_path):
    file = tmp_path / "choice.db"
    with app(file, notes=False) as (client, model):
        store = client.app.state.core.store
        now = store.now()
        store.clock = lambda: now
        for op, value in [("add", "紅茶"), ("temporary", "水"), ("temporary", "烏龍茶")]:
            trace, _, _ = ask(client, model, f"我選{value}", facts=[("我", "飲料", value, op, "", "drink")])
            assert trace["fact_results"] in (["ADD"], ["UPDATE"])
        with store.transaction() as db:
            rows = [m for m in store.list(db, "case", history=True) if m.kind == "preference"]
            assert [x.value for x in at(rows, "current")] == ["烏龍茶"]
            assert [x.value for x in at(rows, "usual")] == ["紅茶"]
            assert [x.value for x in at(rows, "history")] == ["紅茶"]
            choice = at(rows, "current")[0]
            now += timedelta(seconds=1)
            edited = store.correct(db, "case", choice.id, "水")
            assert edited.expires_at == choice.expires_at
        command(client, 1, "end")
    with app(file, day=2) as (client, model):
        store = client.app.state.core.store
        store.clock = lambda: edited.expires_at
        ask(client, model, "這次你會挑哪杯？", day=2)
        values = [v["value"] for v in model.packet["evidence"].values() if v.get("attribute") == "drink"]
        assert values == ["紅茶"]


def test_journal_can_expire_data_before_runtime_builds_the_next_context():
    with app() as (client, model):
        store = client.app.state.core.store
        now = store.now()
        store.clock = lambda: now
        ask(client, model, "今天我選綠茶。", facts=[("我", "飲料", "綠茶", "temporary", "", "drink")],
            receipt=True, spoken="那綠茶給你。")
        now += timedelta(seconds=store.policy.temporary_seconds)
        assert not [m for m in memories(client) if m["kind"] == "preference"]
        ask(client, model, "你還有什麼想法？")
        assert "綠茶" not in str(model.packet)
        assert "綠茶" not in str(model.actor_input)


def test_long_chains_cannot_displace_siblings_or_overrun_budget():
    chains = [[(i, j) for j in range(60)] for i in range(11)]
    picked = diverse_chains(chains)
    assert len(picked) == len(set(picked)) == 36
    for i in range(11):
        assert {(i, 0), (i, 1), (i, 59)} <= set(picked)


@pytest.mark.parametrize("target,expected", [("", False), ("book_01", False), ("book_02", True)])
def test_planned_execution_requires_matching_observation_after_restart(tmp_path, target, expected):
    file = tmp_path / "future.db"
    with app(file) as (client, model):
        ask(client, model, "等我下次來再一起讀。", plan=["propose", "", "一起讀第二本", "見面時", 2],
            update={"plan_execution": "inspect@book_02"})
        command(client, 1, "end")
    with app(file, day=2) as (client, model):
        trace, frames, req = ask(client, model, "好啊。", day=2, task="g0", receipt=True,
                                   plan=["pursue", "g0", "", "", 2], action="inspect" if target else "none",
                                   target=target, spoken="你坐這邊。")
        assert not trace["error"]
        assert model.packet["continuity"]["opportunities"]["g0"]["requires"] == "inspect@book_02"
        if target:
            result = feedback(frames[-1])
            result.update(profile_id=req["profile_id"], session_id=req["session_id"])
            assert client.post("/v1/actions/results", json=result).json()["status"] == "succeeded"
        ask(client, model, "早安。", day=2)
        assert bool(model.packet["continuity"]["opportunities"]) != expected


def test_repair_must_not_cancel_authorized_motion_or_change_feelings():
    from yining_agent import episodes

    with app() as (client, model):
        original = model._complete

        async def repair(job):
            if job["messages"][0]["content"].startswith(episodes.READ) and "invalid" in job["messages"][1]["content"]:
                model.input.update(facts=[], action="none", target="", feeling=[9, 0, 0, 0, 0, 0, 0, 0])
            return await original(job)

        model._complete = repair
        trace, frames, _ = ask(client, model, "一起看第一本。", facts=[["malformed"]],
                                action="inspect", target="book_01", spoken="坐近一點吧。")
        assert trace["coverage_retry"] and frames[-1]["actions"][0]["target_id"] == "book_01"
        assert next(x for x in memories(client) if x["perspective"])["perspective"]["feeling"]["anger"] == 5


@pytest.mark.parametrize("review_period,other_owner,expected", [
    ("history", False, "history"), ("", False, "current"), ("history", True, "current"),
])
def test_time_comparison_requires_agreement_and_one_version_chain(review_period, other_owner, expected):
    from types import SimpleNamespace
    from yining_agent import episodes, resolution

    def row(status, owner):
        return SimpleNamespace(kind="note", expires_at=None, status=status,
                               entry=SimpleNamespace(subject_id=owner), binding=SimpleNamespace(slot="title"))

    book = SimpleNamespace(handles={"x": row("active", "a"), "y": row("superseded", "b" if other_owner else "a")})
    read = episodes.Reading.model_construct(recall=True, period="current", select=["x", "y"])
    review = SimpleNamespace(period=review_period, speech="ok", grounded="memory", answers=["x", "y"])
    result = resolution.reconcile_period(book, read, review, SimpleNamespace(refs=["x", "y"]))
    assert result.period == expected
    assert resolution.reconcile_period(book, read, review, SimpleNamespace(refs=["x"])).period == "current"


def test_unsupported_plan_is_rejected_without_dropping_unrelated_testimony():
    with app() as (client, model):
        trace, _, _ = ask(client, model, "我喜歡水。", facts=[("我", "飲料", "水", "add", "", "drink")],
                          plan=["propose", "", "開窗", "下回", 2], update={"plan_execution": "toggle@window"})
        assert trace["fact_results"] == ["ADD"]
        assert all(not r["perspective"] or r["perspective"]["progress"] == "none" for r in memories(client))


@pytest.mark.parametrize("value,score", [(.73, 7), (.87, 8), (0, 0), (1, 1), (9, 9)])
def test_normalized_certainty_does_not_discard_confirmed_facts(value, score):
    with app() as (client, model):
        appraisal = dict(relevance=8, valence=1, certainty=value, agency=3, coping=5,
                         intensity=4, threat=2, reserve=0)
        trace, _, _ = ask(client, model, "我常聽爵士。", facts=[("我", "曲風", "爵士", "add", "")],
                          update=dict(appraisal=appraisal))
        assert trace["fact_results"] == ["ADD"] and not trace.get("reading_retry_field")
        mind = next(x["perspective"] for x in memories(client) if x["perspective"])
        assert mind["certainty"] == pytest.approx(score / 9)


@pytest.mark.parametrize("quote,who,expected", [
    ("現在偏愛古典樂", "我", True), ("沒有提到的字", "我", False),
    ("聽爵士", "我", False), ("現在偏愛古典樂", "同學", False),
])
def test_alignment_only_accepts_unambiguous_approved_literal(quote, who, expected):
    with app() as (client, model):
        model.secondary = dict(approved=[1], subjects={"1": who}, spans={"1": quote})
        trace, _, _ = ask(client, model, "我之前聽爵士，現在偏愛古典樂。",
                          facts=[("我", "曲風", "古典樂", "add", "")])
        assert bool(trace["fact_results"]) == expected


@pytest.mark.parametrize("who", ["self", "question"])
def test_polite_question_can_request_pointing_without_authorizing_new_facts(who):
    with app() as (client, model):
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        ask(client, model, "我愛喝紅茶。", facts=[("我", "飲料", "紅茶", "add", "")])
        trace, frames, _ = ask(client, model, "可以按平時喜好幫我選一杯嗎？", who=who, action="recommend",
                               refs=["e0"], spoken="紅茶應該適合你。", grounded="memory", recall=True)
        assert not trace["error"] and frames[-1]["actions"][0]["target_id"] == "tea_black"
