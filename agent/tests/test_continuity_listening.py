"""A delivery cue may refer only to the words confirmed in this visit."""
from types import SimpleNamespace

import pytest

from yining_agent import perspective, portrayal
from yining_agent.working import WorkingSet


def add(work, turn, text, reply):
    source = "text" if text else "ambient"
    req = SimpleNamespace(profile_id="profile", session_id="visit", date_number=1, turn_id=turn,
                          input=SimpleNamespace(text=text or "…", source=source))
    work.add(req, SimpleNamespace(speech_before=reply), SimpleNamespace(replaces=False, mind=None))
    return req


def receipt(req, count, *, complete=False):
    return SimpleNamespace(profile_id=req.profile_id, session_id=req.session_id, turn_id=req.turn_id,
                           characters=count, complete=complete)


def test_only_the_acknowledged_prefix_reaches_dialogue_and_a_replay_can_finish_it():
    work = WorkingSet()
    prefix, suffix = "這個字是𠮷。", "我想把它印在封面上。"
    req = add(work, "one", "你想印什麼？", prefix)
    assert work.extend(req, suffix)
    assert not work.present(receipt(req, len(prefix), complete=True))
    pending = work.view(req)[0]["recent"]
    player = ["玩家", req.input.text]
    assert perspective.last_delivery(pending) == dict(status="pending", characters=0)
    assert perspective.dialogue(pending) == [player] and portrayal.last_exchange(pending) is None
    assert prefix not in str(pending) and suffix not in str(pending)

    assert work.present(receipt(req, len(prefix)))
    cut = work.view(req)[0]["recent"]
    assert perspective.last_delivery(cut) == dict(status="interrupted", characters=len(prefix))
    assert perspective.dialogue(cut) == [player, ["以寧", prefix]]
    assert suffix not in str(cut) and portrayal.last_exchange(cut) is None
    assert not work.extend(req, "不能再接。")

    full = prefix + suffix
    assert work.present(receipt(req, len(full), complete=True))
    replay = work.view(req)[0]["recent"]
    assert perspective.last_delivery(replay) == dict(status="delivered", characters=len(full))
    assert perspective.dialogue(replay) == [player, ["以寧", full]]
    assert portrayal.last_exchange(replay) == dict(player=req.input.text, yining=full)
    # A receipt cannot change the earlier consent-filtered snapshot mid-review.
    assert suffix not in str(cut) and prefix not in str(pending)


@pytest.mark.parametrize("text", ["", "你想接著說嗎？"])
def test_an_unheard_turn_cannot_borrow_an_earlier_reply(text):
    work = WorkingSet()
    first = add(work, "first", "早安。", "早。")
    assert work.present(receipt(first, 2, complete=True))
    audible = perspective.dialogue(work.view(first)[0]["recent"])
    hidden = "其實我還有個想法。"
    req = add(work, "second", text, hidden)
    expected = audible + ([["玩家", text]] if text else [])
    for status in ("pending", "interrupted"):
        if status == "interrupted":
            assert work.present(receipt(req, 0))
        recent = work.view(req)[0]["recent"]
        assert perspective.last_delivery(recent) == dict(status=status, characters=0)
        assert hidden not in str(recent) and perspective.dialogue(recent) == expected
        assert portrayal.last_exchange(recent) is None
    latest = add(work, "third", "先換個話題。", "")
    assert not work.present(receipt(req, len(hidden), complete=True))
    assert perspective.last_delivery(work.view(latest)[0]["recent"]) is None
    assert perspective.last_delivery([]) is None


def test_pending_cannot_grant_dialogue_or_hide_an_independent_room_receipt():
    event = dict(action="look_at", status="succeeded")
    recent = [dict(player="看那邊。", yining="未確認的文字。", cut=False, pending=True, outcomes=[event])]
    assert perspective.last_delivery(recent) == dict(status="pending", characters=0)
    assert perspective.dialogue(recent) == [["玩家", "看那邊。"], ["場景回執", [event]]]
    assert portrayal.last_exchange(recent) is None


@pytest.mark.parametrize("status", ["pending", "interrupted", "delivered"])
def test_the_actor_and_reviewer_see_the_same_receipt_without_the_unheard_suffix(monkeypatch, status):
    from test_continuity_runtime import performance
    from test_episodes import app, ask

    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    question = "妳想怎麼畫？"
    prefix, suffix = "我想想。", "空白的地方畫一隻飛魚。"
    full = prefix + suffix
    confirmed = {"pending": "", "interrupted": prefix, "delivered": full}[status]
    with app() as (client, model):
        with performance(model, full):
            first, _, req = ask(client, model, question)
        assert not first["error"]
        if status != "pending":
            ack = dict(profile_id=req["profile_id"], session_id=req["session_id"], turn_id=req["turn_id"],
                       complete=status == "delivered", characters=len(confirmed))
            assert client.post("/v1/presentation", json=ack).json()["accepted"]
        with performance(model, "那就走吧。") as calls:
            trace, _, _ = ask(client, model, "一起出去散步嗎？")
        assert not trace["error"]
        packets = dict(calls)
        for view in (packets["ContinuousTurn"], packets["PresentReview"]):
            assert view["last_delivery"] == dict(status=status, characters=len(confirmed))
            assert view["recent"] == [["玩家", question]] + ([["以寧", confirmed]] if confirmed else [])
            if status == "delivered" and view is packets["PresentReview"]:
                assert view["last_exchange"] == dict(player=question, yining=full)
            else:
                assert "last_exchange" not in view
                if status != "delivered":
                    assert suffix not in str(view)


@pytest.mark.parametrize("runtime,mode,notes", [
    ("continuity", "NoMemory", True),
    ("continuity", "FullSystem", False),
    ("grounded", "FullSystem", True),
])
def test_delivery_is_session_local_and_keeps_the_legacy_wire_format(monkeypatch, runtime, mode, notes):
    from test_continuity_runtime import performance
    from test_episodes import app, ask, command

    monkeypatch.setenv("YINING_AGENT_RUNTIME", runtime)
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    question, hidden = "你想畫什麼？", "冰原上的捕夢網。"
    with app(mode=mode, notes=notes) as (client, model):
        with performance(model, hidden):
            trace, _, _ = ask(client, model, question)
        assert not trace["error"]
        if not notes:
            command(client, 1, "end")
            command(client, 1, "next")
        with performance(model, "進來吧。") as calls:
            trace, _, _ = ask(client, model, "我來了。", day=1 if notes else 2)
        assert not trace["error"]
        expected = [["玩家", question]] if runtime == "grounded" else []
        packets = [view for name, view in calls if name.endswith(("Review", "Turn"))]
        assert len(packets) == 2
        for view in packets:
            assert "last_delivery" not in view and "last_exchange" not in view
            assert view["recent"] == expected and hidden not in str(view)
