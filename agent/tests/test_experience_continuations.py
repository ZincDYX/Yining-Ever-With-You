"""Two independent reviews, simulated wire responses and real SQLite snapshots."""
import pytest

from test_episodes import app, ask, command
from test_lived_experience import notes, report
from yining_agent import adjudication, episodes, source_scope
from yining_agent.memory.continuations import corroborate
from yining_agent.memory.facts import Claim
from yining_agent.memory.proofs import experience_excerpt, support


PAIR = [["u0", "u1", "我"]]


def pair_vote(m, *, tail=False, retract=False):
    m.source_vote = dict(owner="unclear", presentation="unspecified", disclosures=["u0"], continuations=PAIR)
    report(m, citations={"0": "u1" if tail else "u0"}, antecedents={"0": "u0"} if tail else {},
           continuations=PAIR, retractions=[0] if retract else [])


@pytest.mark.parametrize("utterance,topic,tail", [
    ("我完成了古谱修复，补回了最后三页", "古譜修復", False),
    ("週三我去參賽,  拿到了評審獎", "評審獎", True),
    ("我登上了北峰，拍到了雲海", "北峰，拍到了雲海", False),
])
def test_only_the_approved_pair_is_persisted_and_recalled(tmp_path, utterance, topic, tail):
    path = tmp_path / "two-parts.db"
    with app(path) as (c, m):
        pair_vote(m, tail=tail)
        trace, _, _ = ask(c, m, utterance + "。先聊到這裡吧。", source="asr",
                          facts=[("我", "經歷進展", topic, "add", "", "experience")])
        assert trace.get("fact_results") == ["ADD"] and not trace.get("coverage_retry")
        row, = notes(c)
        assert row["content"] == utterance and row["value"] in utterance
        assert "先聊到這裡" not in str(row)
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        ask(c, m, "上次聊的近況還記得嗎？", who="question", recall=True, day=2,
            grounded="memory", refs=["e0"], spoken="你說過" + topic + "。")
        for packet in (m.packet, m.actor_input):
            item = packet["evidence"]["e0"]
            assert item["source"] == utterance and item["topic"] == row["value"]
            assert "經歷進展" not in str(item)


def excerpt(text, *, first=PAIR, second=PAIR, disclosures=("u0",), topic="畫展", tail=False,
            extra=False, source_owner="unclear", source_text=None):
    source = source_scope.SourceScope(owner=source_owner, presentation="unspecified",
                                      disclosures=list(disclosures), continuations=first)
    source = source.grounded(source_text or text)
    verdict = adjudication.InputAudit(event="none", approved=[0], coverage=True, mind=True, action=False,
                                      subjects={"0": "我"}, citations={"0": "u1" if tail else "u0"},
                                      antecedents={"0": "u0"} if tail else {}, direct=[0], continuations=second)
    verdict = corroborate(verdict, source)
    claims = [Claim("我", "參展進度", topic, "add", "", "experience")]
    if extra:
        claims.append(Claim("室友", "認識", "畫家", "add", ""))
    proof = support(0, claims[0], claims, verdict, text)
    return experience_excerpt(0, claims, proof, verdict, text)


@pytest.mark.parametrize("changes", [
    dict(first=[]), dict(second=[]), dict(first=[["u0", "u1", "他"]]), dict(second=[["u0", "u2", "我"]]),
    dict(second={"u0": "u1"}), dict(second=PAIR * 2), dict(disclosures=["u0", "u1"]),
    dict(source_owner="mixed"), dict(extra=True), dict(source_text="我參加了畫展，入選年度展覽"),
])
def test_invalid_dependency_keeps_a_narrower_valid_claim(changes):
    assert excerpt("我參加了畫展，室友認識畫家", **changes) == "我參加了畫展"


@pytest.mark.parametrize("join", ["，", ", "])
def test_different_unit_counts_do_not_discard_a_complete_quoted_span(join):
    text = f"我結束了野外實習{join}繪出了兩張地形圖"
    span = f"野外實習{join}繪出了兩張地形圖"
    with app() as (c, m):
        pair_vote(m)
        m.source_vote.update(disclosures=["u0", "u1"], continuations=[])
        trace, _, _ = ask(c, m, text, facts=[("我", "實習成果", span, "add", "", "experience")])
        assert trace["claims"] == ["confirmed"] and not trace.get("coverage_retry")
        row, = notes(c)
        assert row["content"] == text
    opts = dict(first=[], disclosures=("u0", "u1"))
    assert excerpt(text, topic="野外實習", **opts) == "我結束了野外實習"
    assert not excerpt(text, topic=span, second=[], **opts)
    assert not excerpt(text, topic=span, source_owner="other", **opts)
    assert not excerpt(text, topic=span, first=[[False, True, "我"]], disclosures=("u0", "u1"))


@pytest.mark.parametrize("join", ["。", "；", "\n", "！", "，我", "，「", "，" + "長" * 65])
def test_scope_cannot_cross_a_sentence_quote_repeated_owner_or_length_limit(join):
    assert excerpt("我參加了畫展" + join + "入選年度展覽") == "我參加了畫展"


def test_tail_needs_both_citations_and_the_whole_report_needs_a_literal_anchor():
    raw = "我參加了畫展，入選年度展覽"
    assert not excerpt(raw, topic="年度展覽")
    assert not excerpt(raw, topic="年度展覽", tail=True, first=[])
    assert not excerpt(raw, topic="畫展獲選年度展覽")


def duplicated_report(m, reverse=False):
    pair_vote(m)
    first, second = (1, 0) if reverse else (0, 1)
    m.secondary.update(approved=[0, 1], direct=[0, 1], subjects={"0": "我", "1": "我"},
                       citations={str(first): "u0", str(second): "u1"})
    facts = [("我", "競賽", "樂器大賽", "add", "", "experience"),
             ("我", "參賽結果", "創意獎", "add", "", "experience")]
    return facts[::-1] if reverse else facts


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("separate", [True, False])
def test_same_approved_occurrence_uses_one_storage_operation_in_source_order(reverse, separate):
    with app() as (c, m):
        clause = "我參加了樂器大賽，拿到創意獎"
        facts = duplicated_report(m, reverse)
        if separate:
            m.source_vote.pop("continuations")
            m.source_vote["disclosures"] = ["u0", "u1"]
            m.secondary["continuations"] = [[0, 1, "我"]]
        trace, _, _ = ask(c, m, clause + "。下次再聊。", facts=facts)
        assert trace.get("fact_results") == ["ADD"] and not trace.get("coverage_retry")
        record, = notes(c)
        assert record["content"] == clause and record["value"] == "樂器大賽"
        assert c.delete("/v1/memories/" + record["id"] + "?profile_id=case").is_success
        assert not notes(c)


@pytest.mark.parametrize("change", ["unreviewed", "retracted", "different_owner", "citation", "unrelated",
                                      "no_consent", "no_approval", "no_source", "quotation", "bad_parent",
                                      "bool_index", "mixed_source"])
def test_multiple_candidates_do_not_expand_evidence_authority(change):
    with app(notes=change != "no_consent") as (c, m):
        original = m._complete

        async def without_additional_proof(job):
            if job["messages"][0]["content"].startswith((episodes.BOUNDARY + adjudication.FACT_BINDINGS,
                                                         episodes.BOUNDARY + adjudication.REPORT_BINDINGS)):
                return '{"rows":[]}'
            return await original(job)

        m._complete = without_additional_proof
        facts = duplicated_report(m)
        text = "我參加了樂器大賽，拿到創意獎。"
        if change == "unreviewed":
            m.secondary["direct"] = [0]
        if change == "retracted":
            facts[1] = ("我", "參賽結果", "創意獎", "correct", "e0", "experience")
            m.secondary["retractions"] = [1]
        if change == "different_owner":
            text = "我參加了樂器大賽，社長拿到創意獎。"
            facts[1] = ("社長", "參賽結果", "創意獎", "add", "", "experience")
            m.secondary["subjects"]["1"] = "社長"
        if change == "citation":
            m.secondary["citations"]["1"] = "u2"
        if change == "unrelated":
            m.source_vote["disclosures"] = ["u0", "u1"]
        if change == "no_approval":
            m.secondary["approved"] = [0]
        if change == "no_source":
            m.source_vote["continuations"] = []
        if change in ("bool_index", "mixed_source"):
            m.source_vote.pop("continuations")
            m.source_vote["disclosures"] = ["u0", "u1"]
            if change == "bool_index":
                m.secondary["continuations"] = [[False, True, "我"]]
            else:
                m.source_vote["owner"] = "mixed"
        if change == "quotation":
            text = "朋友說「我參加了樂器大賽，拿到創意獎」。"
        if change == "bad_parent":
            facts[0] = ("我", "競賽", "沒有出現的名稱", "add", "", "experience")
        trace, _, _ = ask(c, m, text, facts=facts)
        assert "merged" not in trace.get("claims", [])
        assert not any("樂器大賽" in r["content"] and "創意獎" in r["content"] for r in notes(c))


def only_review_current_evidence(model):
    complete = model._complete

    async def no_more_proof(job):
        instruction = job["messages"][0]["content"]
        if instruction.startswith(episodes.BOUNDARY + adjudication.CLAUSE_OWNERS):
            return '{"links":{},"direct":[]}'
        if instruction.startswith(episodes.BOUNDARY + adjudication.FACT_BINDINGS):
            return '{"rows":[]}'
        return await complete(job)

    model._complete = no_more_proof


@pytest.mark.parametrize("topic,result", [("演讲课", "短篇独白"), ("天文观测", "月面照片")])
@pytest.mark.parametrize("reverse", [False, True])
def test_dependent_detail_retains_original_quote_without_creating_property(topic, result, reverse):
    with app() as (c, model):
        duplicated_report(model, reverse)
        only_review_current_evidence(model)
        model.source_vote.update(owner="player", disclosures=["u0", "u1"])
        model.secondary["continuations"] = [[0, 1, "我"]]
        text = f"我参加了{topic}，完成了一份{result}"
        facts = [("我", "社团活动", topic, "add", "", "experience"),
                 ("我", "作品名称", result, "add", "", "attribute")]
        trace, _, _ = ask(c, model, text, facts=facts[::-1] if reverse else facts)
        assert sorted(trace["claims"]) == ["confirmed", "merged"]
        row, = notes(c)
        assert row["content"] == text and row["value"] == topic
        assert c.delete("/v1/memories/" + row["id"] + "?profile_id=case").is_success
        assert not notes(c)


@pytest.mark.parametrize("condition", ["missing_link", "different_link", "preference", "owner", "retracted"])
def test_incidental_property_cannot_gain_authority_from_proximity(condition):
    with app() as (c, model):
        facts = duplicated_report(model)
        model.source_vote.update(owner="player", disclosures=["u0", "u1"])
        facts[1] = ("我", "作品", "小夜曲", "add", "", "attribute")
        if condition == "missing_link":
            model.source_vote.pop("continuations")
        elif condition == "different_link":
            model.source_vote.update(continuations=[["u1", "u2", "我"]])
        elif condition == "preference":
            facts[1] = (*facts[1][:5], "music")
        elif condition == "owner":
            model.secondary["subjects"]["1"] = "同學"
        else:
            model.secondary["retractions"] = [1]
        only_review_current_evidence(model)
        trace, _, _ = ask(c, model, "我參加了樂器大賽，完成了一首小夜曲。", facts=facts)
        assert "merged" not in trace.get("claims", [])
        assert not any("樂器大賽" in r["content"] and "小夜曲" in r["content"] for r in notes(c))


@pytest.mark.parametrize("mode,consent", [("FullSystem", False), ("NoMemory", True)])
def test_independent_reviews_never_grant_consent(mode, consent):
    with app(mode=mode, notes=consent) as (c, m):
        pair_vote(m)
        ask(c, m, "我試做了木印，刻好了鳥羽。", facts=[("我", "木印製作", "木印", "add", "", "experience")])
        assert not notes(c)


@pytest.mark.parametrize("operation", ["delete", "clear", "correct"])
def test_removal_or_correction_does_not_reintroduce_a_detail(tmp_path, operation):
    path = tmp_path / "withdraw.db"
    with app(path) as (c, m):
        pair_vote(m)
        ask(c, m, "我參加了首映會，拿到金色票根。", facts=[("我", "入場", "首映會", "add", "", "experience")])
        row, = notes(c)
        assert "金色票根" in row["content"]
        if operation == "delete":
            assert c.delete("/v1/memories/" + row["id"] + "?profile_id=case").is_success
        elif operation == "clear":
            assert c.post("/v1/memories/clear", json={"profile_id": "case", "confirm": True}).is_success
        else:
            pair_vote(m, retract=True)
            trace, _, _ = ask(c, m, "我搞錯了首映會的贈品，拿到銀色書籤。",
                              facts=[("我", "禮物", "首映會", "correct", "e0", "experience")])
            assert trace["fact_results"] == ["CORRECT"]
        with c.app.state.core.store.transaction() as db:
            if operation != "correct":
                assert not db.execute("SELECT 1 FROM mem_records WHERE id=?", (row["id"],)).fetchone()
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        ask(c, m, "昨天聊到的那件事呢？", who="question", day=2)
        assert "金色票根" not in str(m.packet) and "金色票根" not in str(m.actor_input)
        assert ("銀色書籤" in str(m.packet)) == (operation == "correct")
