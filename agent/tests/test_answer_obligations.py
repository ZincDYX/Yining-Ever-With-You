"""The number of answers, source clauses and usable citations can differ."""
import json
from contextlib import closing
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from test_episodes import app, ask, command
from yining_agent import adjudication, answer_parts, episodes, perspective
from yining_agent.memory import MemoryRecord, MemoryStore
from yining_agent.memory.context import directory
from yining_agent.memory.ledger import Assertion, apply
from yining_agent.resolution import EvidenceScope
from yining_agent.source_scope import QuestionScope, SourceScope
from yining_agent.turn_proposal import PASSIVE


def shared(player, parts, **changes):
    vote = dict(owner="mixed", owner_words="我", subjects=["我", "我室友"],
                presentation="unspecified", questions=parts)
    return SourceScope.model_validate({**vote, **changes}, context={"player": player}).grounded(player)


@pytest.mark.parametrize("parts", [
    [["memory", "u0"], ["memory", 0]],
    [["memory", 0], ["other", "我和我室友各自用什么乐器？"]],
    [["other", "我和我室友各自用什麼樂器"], ["memory", "u0"]],
    [["memory", "我和我室友各自用什么乐器"], ["other", "我和我室友各自用什么乐器"]],
])
def test_shared_clause_keeps_people_and_separate_feeling(parts):
    player = "我和我室友各自用什么乐器？你现在紧张吗？"
    reading = shared(player, parts + [["feeling", "u1"]])
    assert reading.questions == [("memory", "我"), ("memory", "我室友"), ("feeling", "你现在紧张吗")]
    assert reading.memory_subjects(player) == {"我", "室友"}
    assert not answer_parts.complete(reading.questions, ["圆号", "木琴", ""], "你用圆号，你室友用木琴。")


@pytest.mark.parametrize("kinds,changes", [
    (["memory", "feeling"], {}),
    (["setting", "memory"], {}),
    (["other", "other"], {}),
    (["memory", "other"], dict(presentation="request_display")),
    (["memory", "other"], dict(subjects=["我", "我助教"])),
    (["memory", "other"], dict(question="biography", premise="以前")),
    (["memory", "memory", "other"], {}),
])
def test_cannot_resolve_a_disputed_scope_by_counting_clauses(kinds, changes):
    with pytest.raises(ValidationError, match="distinct spans"):
        shared("以前我和我室友各用什么乐器？", [[kind, "u0"] for kind in kinds], **changes)


def test_correspondence_uses_disjoint_occurrences_in_any_order():
    parts = [("memory", "原来的地名"), ("memory", "地标")]
    # Taking the first occurrence of the longer quote precludes a valid
    # assignment. A second identical occurrence resolves the ambiguity.
    assert answer_parts.complete(parts, ["白桦林", "林口"], "林口在白桦林口附近，地名叫白桦林。")
    assert answer_parts.complete(parts, ["白桦林", "林口"], "白桦林口，原来叫白桦林。")
    assert not answer_parts.complete(parts, ["白桦林", "林口"], "白桦林口。")
    assert not answer_parts.complete(parts, ["白桦林", "林中"], "白桦林口，原来叫白桦林。")


def test_event_without_testimony_does_not_explain_the_present_emotion():
    questions = [("memory", "我那天说了什么"), ("feeling", "你还担心吗")]
    rows = {"e0": {"event": "promise", "source": ""}, "e1": {"event": "care", "source": "我会来"}}
    view = answer_parts.review_view(questions, {"evidence": perspective.views(rows),
                                                "以寧草稿": {"refs": ["e0"]}})
    correction = dict(objective={}, evidence=rows, revision="")
    answer_parts.revise(questions, correction)
    for packet in (view, correction["objective"]):
        assert packet["answer_sources"] == {"memory": "evidence", "feeling": "state"}
        assert packet["無原話，不能還原所說內容"] == ["e0"]
    assert view["check_voices"] and "frame" not in view and "chosen" not in view


def test_legacy_player_preference_and_attributed_note_share_a_review_after_reload(tmp_path):
    path = tmp_path / "preferences.db"
    facts = [Assertion("我", "飲品偏好", "綠茶", "add", category="drink"),
             Assertion("我室友", "飲品偏好", "蕎麥茶", "add")]
    with closing(MemoryStore(path)) as store, store.transaction() as db:
        for i, fact in enumerate(facts):
            req = SimpleNamespace(profile_id="case", session_id="a", turn_id=f"t{i}", date_number=1,
                                  input=SimpleNamespace(text=f"{fact.subject}喜歡{fact.literal}。"))
            assert apply(store, db, req, fact, consent=True) == "ADD"
    player = "我和我室友平时各喜欢喝什么？"
    with closing(MemoryStore(path)) as store, store.transaction() as db:
        rows = store.properties(db, "case")
        # Current writers store a binding. Replay the earlier wire format
        # through the real entry projection for an old player preference.
        rows = [MemoryRecord.model_validate(dict(row.model_dump(exclude={"binding", "entry"}), schema_version=1))
                if row.kind == "preference" else row for row in rows]
        book = directory(db, "case", rows, player, 2, True, store.now())
    pref, = [row for row in rows if row.kind == "preference"]
    assert not pref.binding and pref.entry.subject_id == "player"
    handles = list(book.handles)
    read = SimpleNamespace(action="none", recall=True, select=handles, period="current", day=0)
    vote = adjudication.SpeechAudit(roles="aligned", speech="ok", grounded="memory", answers=handles)
    source = shared(player, [["memory", "u0"], ["memory", "u0"]])
    scope = EvidenceScope.resolve(book, player, read, vote, source)
    assert not scope.clarify and scope.required == set(handles) and len(handles) == 2
    assert not source.excludes(pref)
    assert source.model_copy(update={"owner": "other"}).excludes(pref)
    # The database projection can resolve a known owner, never override a
    # missing second vote, a different period, or a proposed action.
    vote.answers = handles[:1]
    assert EvidenceScope.resolve(book, player, read, vote, source).clarify
    vote.answers = handles
    read.period = "former"
    assert not EvidenceScope.resolve(book, player, read, vote, source).allowed
    read.period, read.action = "current", "recommend"
    assert EvidenceScope.resolve(book, player, read, vote, source).clarify


def test_cross_session_owner_review_in_answer_order(tmp_path):
    path = tmp_path / "separate.db"
    with app(path) as (client, model):
        model.secondary = dict(citations={"0": "u0", "1": "u1"}, subjects={"0": "我", "1": "我室友"}, direct=[0])
        trace, _, _ = ask(client, model, "我用的是圆号，我室友用的是木琴。", who="other",
                          facts=[("我", "乐器", "圆号", "add", ""), ("我室友", "乐器", "木琴", "add", "")])
        assert trace["fact_results"] == ["ADD", "ADD"]
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        player = "我和我室友各自用什么乐器？"
        model.source_vote = dict(owner="mixed", owner_words="我", subjects=["我", "我室友"],
                                 presentation="unspecified", questions=[["memory", "u0"], ["other", player[:-1]]])
        original = model._complete
        reviews = []

        async def judge(job):
            policy, content = [message["content"] for message in job["messages"]]
            if not policy.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return await original(job)
            view = json.loads(content)
            reviews.append(view["questions"])
            vote = dict(roles="aligned", answers=["e0", "e1"], grounded="memory", speech="ok",
                        personal="none", life=[], answer_spans=["圆号", "木琴"])
            if PASSIVE in policy:
                vote.update(passive=True, coherent=True)
            return json.dumps(vote)

        model._complete = judge
        line = "你室友用木琴，你用圆号。"
        trace, frames, _ = ask(client, model, player, day=2, who="question", recall=True,
                               refs=["e0", "e1"], grounded="memory", spoken=line)
        assert reviews == [[["memory", "我"], ["memory", "我室友"]]]
        assert not trace["error"] and trace["repairs"] == 0
        assert frames[-1]["speech_before"] == line and len(frames[-1]["memory_refs"]) == 2
        assert not frames[-1]["actions"]


@pytest.mark.parametrize("summary", ["memory", "feeling"])
def test_voice_only_recovery_requires_all_obligations_and_cannot_grant_ownership(summary):
    text = "我之前住在哪儿？你现在还开心吗？"
    parts = [["memory", "u0"], ["feeling", "u1"]]
    data = dict(question=summary, questions=parts)
    scope = QuestionScope.model_validate(data, context={"player": text})
    result = SourceScope.voice_only(scope)
    assert len(result.questions) == 2 and result.question == "other"
    assert result.owner == "unclear" and result.presentation == "voice"
    for rows in (parts[:1], parts + [parts[0]], [["memory", "u1"], ["feeling", "u8"]]):
        with pytest.raises(ValueError):
            QuestionScope.model_validate(dict(data, questions=rows), context={"player": text})
    with pytest.raises(ValueError):
        SourceScope.model_validate(dict(data, owner="player", presentation="show"), context={"player": text})
