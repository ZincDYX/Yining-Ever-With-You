"""Real SQLite replays. The appraisal proposals are deterministic fixtures."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from yining_agent import adjudication, episodes, working
from yining_agent.memory import MemoryStore
from yining_agent.memory.context import directory
from yining_agent.memory.facts import Claim
from yining_agent.memory.ledger import Assertion, apply
from yining_agent.memory.models import Feeling, Perspective
from yining_agent.memory.proofs import support
from yining_agent.memory.store import _write
from yining_agent.psychology.service import Psychology, unresolved


def request(day, turn, text):
    return SimpleNamespace(profile_id="p", session_id=f"s{day}", date_number=day, turn_id=str(turn),
                           input=SimpleNamespace(text=text))


def record_event(store, db, req, event, *, feeling=3):
    Psychology(store).react(db, "p", req.session_id, req.turn_id, req.input.text,
                            day=req.date_number, story_event=event, linked=True)
    emotion = Feeling(sadness=feeling, joy=0, anger=0, anxiety=0, calmness=0, persistence=2, closeness=0)
    mind = Perspective(feeling=emotion, certainty=1, relevance=.7, valence=-.4, intensity=.5, threat=.5,
                       agency=.5, coping=.5, reserve=.5, reliability=-3, belief="估計", goal="再聊聊",
                       open_question="怎麼回事？", page_choice="none", date=req.date_number, excerpt=req.input.text)
    working.reflection(db, store, req, SimpleNamespace(event=event, mind=mind, links=[]), True)


def view(store, db, query, day=20, consent=True):
    return directory(db, "p", store.context(db, "p"), query, day, consent, store.now())


@pytest.mark.parametrize("mode", ["editor", "speech", "expiry"])
def test_revision_preserves_independent_relationship_evidence_only(tmp_path, mode):
    path = tmp_path / "replay.db"
    store = MemoryStore(path)
    now = store.now()
    store.clock = lambda: now
    source = "那天是我爽約，沒有去取票。"
    with store.transaction() as db:
        record_event(store, db, request(1, 1, source), "breach")
        req = request(2, 2, "我答應會帶紅茶過來。")
        op = "temporary" if mode == "expiry" else "add"
        apply(store, db, req, Assertion("我", "飲品", "紅茶", op, category="drink"), True)
        record_event(store, db, req, "promise")
        # A later quotation repeating an obsolete value is unsafe too.
        record_event(store, db, request(3, 3, "我顺路给你买了红茶。"), "care")
        before = Psychology(store).state(db, "p")
        if mode == "editor":
            store.correct(db, "p", store.properties(db, "p")[0].id, "綠茶")
        elif mode == "speech":
            apply(store, db, request(4, 4, "我說錯了，是綠茶。"),
                  Assertion("我", "飲品", "綠茶", "correct", category="drink"), True)
        else:
            now += timedelta(seconds=store.policy.temporary_seconds)
    store = MemoryStore(path, clock=lambda: now)
    with store.transaction() as db:
        events = view(store, db, "失約時怎麼說？").events
        assert {e["event"]: e["source"] for _, e in events} == {"breach": source, "promise": "", "care": ""}
        assert not any(e["source"] for _, e in view(store, db, "", consent=False).events)
        assert Psychology(store).state(db, "p").relationship == before.relationship
        assert not any(r.perspective and r.perspective.goal for r in store.list(db, "p"))
        issue = next(r for r, e in events if e["event"] == "breach")
        store.delete(db, "p", issue.id)
        assert source not in str(view(store, db, source).evidence)
        assert source not in str(working.relationship_arc(store.list(db, "p"), 20, True)[0])


def test_issue_lookup_uses_consented_source_not_only_event_type(tmp_path):
    store = MemoryStore(tmp_path / "promises.db")
    with store.transaction() as db:
        record_event(store, db, request(1, 1, "我答應你去修復那張舊底片。"), "promise")
        for day in range(2, 16):
            record_event(store, db, request(day, 1, f"第{day}次約好一起散步。"), "promise")
        memory = view(store, db, "那張旧底片的約定還記得嗎？")
        assert len(memory.handles) == 8
        assert any("底片" in e["source"] for e in memory.evidence.values())
        assert not any(e["source"] for e in view(store, db, "底片", consent=False).evidence.values())


def test_reused_turn_ids_keep_the_right_appraisal_and_order(tmp_path):
    store = MemoryStore(tmp_path / "dates.db")
    with store.transaction() as db:
        for day in range(1, 7):
            source = f"第{day}次的事。"
            record_event(store, db, request(day, "first", source), "breach" if day == 2 else "care", feeling=day)
        arc, records = working.relationship_arc(store.list(db, "p"), 6, True)
        assert 2 in [item["day"] for item in arc]
        assert [item["day"] for item in arc] == sorted(r.day for r in records)
        for item in arc:
            assert item["source"] == f"第{item['day']}次的事。"
            assert item["shift"] == {"sadness": item["day"]}


def test_projected_thread_limit_cannot_block_a_valid_fulfillment(tmp_path):
    store = MemoryStore(tmp_path / "pending.db")
    with store.transaction() as db:
        psy = Psychology(store)
        for n, event in enumerate(["mistake", "promise", "betrayal"] + ["mistake"] * 8):
            psy.react(db, "p", "s", str(n), "", story_event=event, day=1)
        rows = store.list(db, "p")
        issue = next(m for m in rows if m.value == "promise")
        psy.react(db, "p", "s", "later", "", story_event="fulfillment", linked=True, parent=issue.id, day=1)
        assert any(e.kind == "fulfillment" and issue.id in e.evidence_refs for e in psy.events(db, "p"))
        pending = unresolved(store.list(db, "p"))
        assert len(pending) <= 6
        assert any(p["event"] == "betrayal" and p["day"] == 1 for p in pending)


def test_structured_sibling_facts_do_not_retain_a_deleted_quotation(tmp_path):
    store = MemoryStore(tmp_path / "owners.db")
    req = request(1, "a", "我的石頭是青色，鄰居的石頭是橘色。")
    with store.transaction() as db:
        for who, color in [("我", "青色"), ("鄰居", "橘色")]:
            apply(store, db, req, Assertion(who, "石頭顏色", color, "add"), True)
        own, other = sorted(store.properties(db, "p"), key=lambda r: r.entry.subject_id != "player")
        assert "橘色" not in own.value
        # Existing saves can have the entire utterance copied into both rows.
        legacy = other.model_copy(update={"value": req.input.text})
        _write(db, legacy, "UPDATE", req.session_id, req.turn_id)
        store.delete(db, "p", own.id)
        only, = store.list(db, "p")
        assert only.entry == other.entry and "青色" not in only.model_dump_json()


def test_long_owner_history_keeps_competing_versions_without_reassigning_the_player(tmp_path):
    store = MemoryStore(tmp_path / "deep.db")
    with store.transaction() as db:
        for day, (op, color) in enumerate([
            ("add", "栗色搭奶白滾邊"), ("update", "暗紫與灰色相間的絨面"), ("temporary", "青灰格紋")
        ], start=1):
            apply(store, db, request(day, 1, f"我的提袋是{color}。"), Assertion("我", "提袋顏色", color, op), True)
        for day in range(4, 51):
            name = f"我的同學{day:02}"
            apply(store, db, request(day, 1, f"{name}的提袋是灰的。"),
                  Assertion(name, "提袋顏色", "灰", "add"), True)
        book = view(store, db, "同学08跟我的提袋颜色？", day=51)
        assert len(book.handles) == 36
        assert any(m.binding.subject == "我的同學08" for m in book.handles.values())
        for period, value in [("current", "青灰格紋"), ("usual", "暗紫與灰色相間的絨面"), ("first", "栗色搭奶白滾邊")]:
            selected = book.eligible(period, 0)
            assert [m.entry.value for m in selected.values() if m.entry.subject_id == "player"] == [value]
        assert len(book.owners) == 48
        assert all(book.ambiguous("同學的提袋呢？", row) for row in book.handles.values()
                   if row.entry.subject_id != "player")


@pytest.mark.parametrize("operation", ["correct", "update"])
def test_predecessor_requires_both_owner_and_property_coordinates(tmp_path, operation):
    store = MemoryStore(tmp_path / "versions.db")
    with store.transaction() as db:
        first = request(1, 1, "學長的畫框是木製的。")
        apply(store, db, first, Assertion("學長", "畫框材質", "木製", "add"), True)
        old, = store.properties(db, "p")
        update = request(2, 1, "学长的铅笔盒换成了金属。")
        wrong = Assertion("学长", "铅笔盒材质", "金属", operation, old.id)
        context = view(store, db, update.input.text)
        bad_link = Claim("学长", "铅笔盒材质", "金属", operation, "e0")
        assert episodes.assertion(bad_link, update.input.text, context) is None
        assert apply(store, db, update, wrong, True) == "CLARIFY"
        assert store.properties(db, "p") == [old]
        update = request(2, 2, "学长的画框材料是金属。")
        same = Assertion("学长", "画框材质", "金属", operation, old.id)
        assert apply(store, db, update, same, True) == operation.upper()
        latest = store.properties(db, "p")[0]
        assert latest.supersedes_id == old.id and latest.entry.subject_id == old.entry.subject_id


@pytest.mark.parametrize("proof", ["潮汐", "我给它改了名字,我现在叫它潮汐", "我現在叫它潮汐"])
def test_unique_verbatim_pair_survives_repeated_subject_and_separator_width(proof):
    text = "我给它改了名字，我现在叫它潮汐。"
    claim = Claim("我", "錄音機名稱", "潮汐", "add", "")
    audit = SimpleNamespace(subjects={"0": "我"}, spans={"0": proof})
    evidence = support(0, claim, [claim], audit, text)
    assert evidence.verified and not evidence.conflict


@pytest.mark.parametrize("proof", ["青鳥", "我給它取名青鳥", "我最近改了名字"])
def test_a_short_span_cannot_claim_another_owners_value(proof):
    text = "我最近改了名字，我的車叫雲杉，教練的車叫青鳥。"
    claim = Claim("我", "車名", "青鳥", "add", "")
    audit = SimpleNamespace(subjects={"0": "我"}, spans={"0": proof})
    evidence = support(0, claim, [claim], audit, text)
    assert evidence.conflict and not evidence.verified


def whole_vote(subjects):
    return adjudication.InputAudit(event="none", approved=[0], whole_source=True, subjects=subjects,
                                   coverage=True, mind=True, action=False)


@pytest.mark.parametrize("subjects", [{}, {"0": "不在原文的人"}, {"1": "我"}])
def test_malformed_whole_source_cannot_turn_into_a_bare_approval(subjects):
    claim = Claim("我", "車色", "藏青", "add", "")
    vote = whole_vote(subjects).bind_claims([claim], "我把車子漆成了藏青。")
    assert not vote.approved


@pytest.mark.parametrize("text", [
    "我選了紫色，阿晴選了藏青。", "阿晴習慣穿藏青，我習慣穿紫色。",
    "我剛買了一件背心。領隊的夾克是藏青。", "我沒選，今天他想穿藏青。",
])
@pytest.mark.parametrize("whole", [True, False])
def test_unreported_second_owner_cannot_be_converted_to_first_person(text, whole):
    claim = Claim("我", "衣服顏色", "藏青", "add", "")
    vote = whole_vote({"0": "我"}).model_copy(update={"whole_source": whole})
    bound = vote.bind_claims([claim], text)
    assert not bound.approved or support(0, claim, [claim], bound, text).conflict


@pytest.mark.parametrize("owner,text", [
    ("我", "藏青，這才是我平時穿的顏色。"),
    ("我", "「藏青」，我最常挑到的就是這種。"),
    ("學伴小安", "藏青，是學伴小安選的顏色。"),
    ("我", "我想過了，以後就選藏青。"),
    ("我", "我試了幾款，最近最喜歡的是藏青，淺灰也喜歡。"),
])
def test_whole_source_keeps_a_fronted_literal_or_implicit_subject(owner, text):
    claim = Claim(owner, "顏色", "藏青", "add", "")
    vote = whole_vote({"0": owner}).bind_claims([claim], text)
    assert vote.approved and support(0, claim, [claim], vote, text).verified


@pytest.mark.parametrize("first,second", [
    ("我畫的山是青綠色", "小唐畫的山是土黃色"),
    ("我的相機是銀色", "表妹的相機是黑色"),
])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_mixed_turn_keeps_both_owners_with_independent_citations(first, second, reverse):
    from test_episodes import app, ask
    with app() as (client, model):
        person = "小唐" if second.startswith("小唐") else "表妹"
        units = [first, second]
        if reverse:
            units.reverse()
        model.secondary = dict(citations={"0": "u" + str(units.index(first)), "1": "u" + str(units.index(second))},
                               subjects={"0": "我", "1": person}, direct=[0])
        trace, _, _ = ask(client, model, "，".join(units) + "。", who="other",
                          facts=[("我", "顏色", first.split("是")[-1], "add", ""),
                                 (person, "顏色", second.split("是")[-1], "add", "")])
        assert model.review_input["source_units"] == {"u0": units[0], "u1": units[1]}
        assert trace["fact_results"] == ["ADD", "ADD"]


@pytest.mark.parametrize("text,ref,owner,direct", [
    ("我的是紫色，表姐的是金色。", "u1", "我", [0]),
    ("我的是紫色，表姐的是金色。", "u8", "我", [0]),
    ("我的是紫色，表姐的是金色。", "u0", "我", []),
    ("表姐說：「我的是紫色」，表姐的是金色。", "u0", "我", [0]),
    ("我室友的是紫色，表姐的是金色。", "u0", "我", [0]),
    ("我是紫色，表姐是金色。", "u0", "表姐", [0]),
    ("我的卡是紫色，表姐的也是紫色。", "u1", "我", [0]),
])
def test_untrusted_reference_cannot_change_the_first_person_owner(text, ref, owner, direct):
    from yining_agent.memory.proofs import direct_player_claim, support
    candidates = [Claim("我", "顏色", "紫色", "add", ""),
                  Claim("表姐", "顏色", "金色" if "金色" in text else "紫色", "add", "")]
    vote = adjudication.InputAudit(event="none", approved=[0, 1], coverage=True, mind=False, action=False,
                                    subjects={"0": owner, "1": "表姐"}, citations={"0": ref, "1": "u1"},
                                    direct=direct)
    proofs = [support(i, fact, candidates, vote, text) for i, fact in enumerate(candidates)]
    assert not direct_player_claim(0, candidates, proofs, vote, text)


def test_citation_can_start_with_value_without_recopying_a_partial_quote():
    from test_episodes import app, ask
    with app() as (client, model):
        model.secondary = dict(citations={"0": "u0"}, subjects={"0": "我"}, direct=[0])
        trace, _, _ = ask(client, model, "藏青色是我挑的，別拿錯了。", facts=[("我", "挑選的顏色", "藏青色", "add", "")])
        assert trace["fact_results"] == ["ADD"] and not trace.get("coverage_retry")
