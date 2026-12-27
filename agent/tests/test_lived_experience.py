"""Scripted reader and reviewer, real API, SQLite and a cold restart."""
from types import SimpleNamespace

import pytest

from test_episodes import app, ask, command, memories
from test_live import body
from yining_agent import adjudication, episodes, perspective
from yining_agent.contracts import TurnRequest
from yining_agent.memory.facts import EXPERIENCE
from yining_agent.memory.ledger import Assertion, at


def report(model, owner="我", **changes):
    model.secondary = dict(subjects={"0": owner}, citations={"0": "u0"},
                           direct=[0] if owner == "我" else [])
    model.secondary.update(changes)


def notes(client):
    return [m for m in memories(client) if m["kind"] == "note"]


@pytest.mark.parametrize("source,owner,unit,label,topic,reply", [
    ("asr", "我", "这周我结束了陶艺驻村", "陶藝駐村順利告一段落", "陶藝駐村", "你說你的陶藝駐村結束了。"),
    ("text", "同學小林", "同學小林昨晚通過了救生員考試", "救生員資格考合格", "救生員考試",
     "你說同學小林通過了救生員考試。"),
])
def test_recall_reuses_reported_clause_not_search_label(tmp_path, source, owner, unit, label, topic, reply):
    path = tmp_path / "reports.db"
    with app(path) as (c, m):
        report(m, owner)
        trace, _, _ = ask(c, m, unit + "，真的好高興！", source=source, who="self" if owner == "我" else "other",
                          facts=[(owner, label, topic, "add", "", "experience")])
        assert trace["fact_results"] == ["ADD"]
        row, = notes(c)
        assert row["content"] == unit
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        _, frames, _ = ask(c, m, "我上次報了什麼好消息？", day=2, who="question", recall=True,
                           refs=["e0"], grounded="memory", spoken=reply)
        assert frames[-1]["speech_before"] == reply
        for packet in (m.packet, m.actor_input):
            evidence = packet["evidence"]["e0"]
            assert evidence["source"] == unit and evidence["topic"] in unit
            assert evidence["day"] == 1 and evidence["experience"]
            assert "shared" not in evidence and "value" not in evidence and label not in str(evidence)


@pytest.mark.parametrize("notes_on,who,vote,claims", [
    (False, "self", {}, []),
    (True, "question", {}, []),
    (True, "hypothetical", {}, []),
    (True, "self", {"direct": []}, []),
    (True, "self", {"citations": {"0": "u1"}}, []),
    (True, "self", {"subjects": {"0": "表妹"}}, []),
    (True, "self", {}, [("我", "材料", "石膏", "add", "", "attribute")]),
])
def test_experience_requires_independent_single_clause_evidence(notes_on, who, vote, claims):
    with app(notes=notes_on) as (c, m):
        report(m, **vote)
        candidate = ("我", "第一次雕塑", "頭像", "add", "", "experience")
        ask(c, m, "我第一次用石膏雕了頭像，表妹還沒見過。", facts=[candidate, *claims], who=who)
        assert not any("頭像" in item["content"] for item in notes(c))


def test_same_topic_is_not_a_mutable_state_across_dates(tmp_path):
    path = tmp_path / "visits.db"
    for day, source in enumerate(("我第一次去了讀書會", "我又參加了讀書會"), 1):
        with app(path, day) as (c, m):
            report(m)
            for expected in ("ADD", "NO_OP"):
                trace, _, _ = ask(c, m, source, day=day, facts=[("我", "參加讀書會", "讀書會", "add", "", "experience")])
                assert trace["fact_results"] == [expected]
            store = c.app.state.core.store
            with store.transaction() as db:
                records = [r for r in store.properties(db, "case") if r.source_kind == EXPERIENCE]
                assert len(at(records, "current")) == day
                assert [r.content for r in at(records, "day", day)] == [source]
            command(c, day, "end")


def test_correction_requires_reviewed_retraction_and_same_reported_topic():
    with app() as (c, m):
        report(m)
        ask(c, m, "我拿到了弦樂賽冠軍。", facts=[("我", "弦樂賽奪冠", "弦樂賽", "add", "", "experience")])
        original, = notes(c)
        for approved, topic in ((False, "弦樂賽"), (True, "速寫賽"), (True, "弦樂賽")):
            report(m, citations={"0": "u1"}, retractions=[0] if approved else [])
            clause = f"我其實拿到的是{topic}亞軍"
            trace, _, _ = ask(c, m, "講錯了，" + clause + "。",
                              facts=[("我", "獲得第二名", topic, "correct", "e0", "experience")])
            record, = notes(c)
            if not approved or topic != "弦樂賽":
                assert record == original
                continue
            assert trace["fact_results"] == ["CORRECT"]
            assert record["supersedes_id"] == original["id"] and record["content"] == clause
            assert record["binding"]["attribute"] == "獲得第二名"


def test_immediate_response_and_review_never_see_the_model_search_description():
    source = "我通過了木工檢定"
    fact = Assertion("我", "模型附加的摘要", "木工檢定", "add", excerpt=source)
    decision = SimpleNamespace(accepted=[fact], action=None, event=None)
    read = SimpleNamespace(recall=False, action="none", who="self", select=[], event="none")
    base = dict(scene=dict(source="text"), character={}, player=source, state={}, avoid_phrasing=[])
    context = perspective.response_context(base, read, decision)
    actor = perspective.actor(context)
    review = perspective.speech_review(context, dict(speech="恭喜啊！", refs=[]))
    assert actor["current_facts"] == review["current_facts"]
    assert actor["current_facts"] == [dict(subject="玩家本人", experience=True, topic="木工檢定", source=source)]
    assert fact.attribute not in str(actor) and fact.attribute not in str(review)


@pytest.mark.parametrize("domain", ["attribute", "experience"])
def test_verified_event_reserves_its_clause_but_not_another_person_or_a_separate_report(domain):
    with app() as (c, m):
        m.secondary = dict(quote="我答應明天去花市", subjects={"0": "我", "1": "同學阿雪", "2": "我"},
                           citations={"0": "u0", "1": "u1", "2": "u2"}, direct=[0, 2])
        trace, _, _ = ask(c, m, "我答應明天去花市，同學阿雪養倉鼠，我還完成了木雕展。",
                          event="promise", facts=[("我", "約定去處", "花市", "add", "", domain),
                                                  ("同學阿雪", "寵物", "倉鼠", "add", "", "attribute"),
                                                  ("我", "木雕展結束", "木雕展", "add", "", "experience")])
        assert trace["claims"] == ["relationship", "confirmed", "confirmed"]
        assert {r["value"] for r in notes(c)} == {"倉鼠", "木雕展"}


def test_supplement_cannot_reclassify_a_reserved_relationship_clause():
    request = body()
    request.update(input=dict(text="昨晚我承認另有對象，朋友晴晴養山雀。", source="text"))
    req = TurnRequest.model_validate(request)
    read = episodes.Reading(who="self", event="none", confidence=.98, recall=False,
                            appraisal=None, feeling=None, reliability=None, facts=[
                                ("我", "承認另有對象", "另有對象", "add", "", "experience"),
                                ("朋友晴晴", "寵物", "山雀", "add", "", "attribute")])
    verdict = adjudication.InputAudit(event="none", approved=[0, 1], direct=[0], coverage=True,
                                      mind=False, action=False, subjects={"0": "我", "1": "朋友晴晴"},
                                      citations={"0": "u0", "1": "u1"})
    result = episodes.authorize(req, read, verdict, SimpleNamespace(handles={}), {}, True, None,
                                event_quote="我承認另有對象")
    assert [(f.subject, f.literal) for f in result.accepted] == [("朋友晴晴", "山雀")]
