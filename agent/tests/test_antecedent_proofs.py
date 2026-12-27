"""Two independently attributed anchors for a single elided subject."""

import pytest

from test_episodes import app, ask, memories
from yining_agent.adjudication import InputAudit
from yining_agent.memory.facts import Claim
from yining_agent.memory.proofs import support


@pytest.mark.parametrize("first,second,owner,one,two", [
    ("这件外套是我自己缝的", "给袖口选的颜色是松绿", "我", "自己缝的", "松绿"),
    ("我挑了棉布", "還用銀線繡了海鷗", "我", "棉布", "海鷗"),
    ("阿棠买了木板", "把书架涂成深蓝色", "阿棠", "木板", "深蓝色"),
    ("我养了一只乌龟", "也喜欢小鹦鹉", "我", "乌龟", "小鹦鹉"),
])
@pytest.mark.parametrize("reverse", [False, True])
def test_independent_owner_anchor_survives_sqlite_write(first, second, owner, one, two, reverse):
    claims = [Claim(owner, "材料", one, "add", ""), Claim(owner, "设计", two, "add", "")]
    if reverse:
        claims.reverse()
    with app() as (client, model):
        model.secondary = dict(citations={str(int(reverse)): "u0", str(int(not reverse)): "u1"},
                               subjects={"0": owner, "1": owner}, direct=[0, 1] if owner == "我" else [],
                               antecedents={str(int(not reverse)): "u0"})
        trace, _, _ = ask(client, model, f"{first}，{second}。", facts=claims,
                          who="self" if owner == "我" else "other")
        assert trace["claims"] == ["confirmed", "confirmed"]
        assert trace["fact_results"] == ["ADD", "ADD"]
        assert {m["value"] for m in memories(client) if m["kind"] == "note"} == {one, two}


def paired(**changes):
    vote = dict(event="none", approved=[0, 1], coverage=True, mind=True, action=False,
                citations={"0": "u0", "1": "u1"}, subjects={"0": "我", "1": "我"},
                antecedents={"1": "u0"}, direct=[0, 1])
    return InputAudit(**{**vote, **changes})


@pytest.mark.parametrize("line,changes", [
    ("我买了陶土。给花瓶选了紫色", {}),
    ("我买了陶土，阿清选了紫色", {}),
    ("我买了陶土，也没选紫色", {}),
    ("我买了陶土，给她选了紫色", {}),
    ("我买了陶土，给姐姐选了紫色", {}),
    ("我买了陶土，也喜欢的不是紫色", {}),
    ("如果我买了陶土，也选紫色", {}),
    ("「我买了陶土，给花瓶选了紫色」", {}),
    ("我买了陶土，给花瓶选了紫色，另一个也是紫色", {}),
    ("我买了陶土，中间有人，给花瓶选了紫色", {"citations": {"0": "u0", "1": "u2"}}),
    ("我买了陶土，给花瓶选了紫色", {"antecedents": {}}),
    ("我买了陶土，给花瓶选了紫色", {"antecedents": {"1": "u8"}}),
    ("我买了陶土，给花瓶选了紫色", {"direct": [0]}),
    ("我买了陶土，给花瓶选了紫色", {"approved": [0]}),
    ("我买了陶土，给花瓶选了紫色", {"subjects": {"0": "我", "1": "阿清"}}),
    ("我买了陶土，给花瓶选了紫色", {"coverage": False}),
    ("我买了陶土，给花瓶选了紫色", {"spans": {"1": "紫色"}}),
])
def test_disputed_antecedent_cannot_authorize_the_second_fact(line, changes):
    items = [Claim("我", "材料", "陶土", "add", ""), Claim("我", "颜色", "紫色", "add", "")]
    vote = paired(**changes).bind_claims(items, line)
    assert support(1, items[1], items, vote, line).conflict


def test_dangling_antecedent_cannot_turn_into_a_bare_approval():
    vote = paired(citations={})
    assert not vote.bind_claims([], "我买了陶土，给花瓶选了紫色").approved


@pytest.mark.parametrize("link,granted", [
    (["u1", "u0", "我"], True),
    (["u1", "u0", "你"], False),
    (["u1", "u9", "我"], False),
    (["u0", "u1", "我"], False),
])
def test_blind_disambiguation_cannot_replace_the_confirmed_speaker_or_literal(link, granted):
    from yining_agent.adjudication import ClauseOwners
    from yining_agent.memory.proofs import split_claims
    text = "我買了松木，把椅子漆成靛藍。"
    claims = [Claim("我", "材料", "松木", "add", ""), Claim("我", "椅子颜色", "靛藍", "add", "")]
    pending = split_claims(claims, text)
    assert pending == {"1": "靛藍"}
    second = ClauseOwners(links={"1": link}, direct=[1])
    initial = paired(antecedents={}, direct=[])
    vote = second.corroborate(initial, claims, pending, text)
    assert support(1, claims[1], claims, vote, text).verified == granted
    assert not initial.antecedents and vote.approved == initial.approved
    denied = paired(antecedents={}, approved=[0])
    assert second.corroborate(denied, claims, pending, text) == denied


@pytest.mark.parametrize("direct", [[], [0]])
def test_grammatical_agent_is_not_a_property_owner(direct):
    from yining_agent.adjudication import ClauseOwners
    from yining_agent.memory.proofs import split_claims
    text = "我買了陶土，給阿嵐挑的顏色是紫色。"
    claims = [Claim("我", "材料", "陶土", "add", ""), Claim("我", "颜色", "紫色", "add", "")]
    second = ClauseOwners(links={"1": ["u1", "u0", "我"]}, direct=direct)
    initial = paired(antecedents={}, direct=[0])
    assert second.corroborate(initial, claims, split_claims(claims, text), text) == initial


@pytest.mark.parametrize("domain,attribute,other,mine", [
    ("drink", "飲品偏好", "紅茶", "綠茶"),
    ("music", "音樂偏好", "爵士", "古典樂"),
    ("book", "閱讀偏好", "漫畫", "小說"),
])
@pytest.mark.parametrize("notes", [True, False])
def test_domain_does_not_grant_a_player_slot_for_another_person(domain, attribute, other, mine, notes):
    with app(notes=notes) as (client, model):
        person = "我的組員阿泉"
        model.secondary = dict(citations={"0": "u0", "1": "u1"}, subjects={"0": person, "1": "我"},
                               direct=[1])
        claims = [[person, attribute, other, "add", "", domain], ["我", attribute, mine, "add", "", domain]]
        tr, _, _ = ask(client, model, f"{person}最喜歡{other}，我自己喜歡{mine}。", facts=claims)
        assert tr["claims"] == ["confirmed" if notes else "consent", "confirmed"]
        rows = memories(client)
        assert len([r for r in rows if r["kind"] == "preference"]) == 1
        assert [r["value"] for r in rows if r["kind"] == "note"] == ([other] if notes else [])


@pytest.mark.parametrize("text, valid", [
    ("我刚做好一个木盒，把外壳漆成灰蓝色。", True),
    ("我剛做好一把傘，給傘面挑了灰藍色。", True),
    ("我刚做好一个木盒。把外壳漆成灰蓝色。", False),
    ("我做了花盆，表姐把外壳漆成灰蓝色。", False),
    ("我做了花盆，给她选了灰蓝色。", False),
])
def test_evidence_for_one_retained_value_uses_the_same_subject_rules(text, valid):
    from yining_agent.memory.proofs import needs_sentence_proof, split_claims
    facts = [Claim("我", "外观颜色", "灰蓝色", "add", "")]
    assert bool(split_claims(facts, text)) == valid
    assert needs_sentence_proof(facts, text) == valid


@pytest.mark.parametrize("prior,valid", [(0, True), ("u0", True), (True, False), (None, False),
                                        (["u0"], True), (["u0", "u1"], False), ("u0,u1", False), (8, False)])
def test_malformed_unit_reference_does_not_reject_an_independent_fact(prior, valid):
    facts = [Claim("我", "材料", "帆布", "add", ""), Claim("我", "提手颜色", "栗色", "add", "")]
    text = "我买了帆布，把提手染成栗色。"
    verdict = paired(antecedents={"1": prior}, citations={"0": "u0", "1": 1})
    assert support(0, facts[0], facts, verdict, text).verified
    assert support(1, facts[1], facts, verdict, text).verified == valid


@pytest.mark.parametrize("unit,origin", [("u1", "u0"), (1, 0), (["u1"], [0])])
def test_independent_recheck_is_limited_to_witnessed_additions(unit, origin):
    from yining_agent.adjudication import FactBindings
    text = "我制好了茶具，把壺蓋塗成銀色。"
    items = [Claim("我", "壺蓋顏色", "銀色", "add", "")]
    row = (0, "我", unit, origin, True)
    review = FactBindings(rows=[row])
    checked = review.bind(items, text)
    assert checked.approved == [0] and checked.antecedents == {"0": "u0"}
    assert not checked.mind and not checked.action and checked.event == "none"
    assert not review.bind([items[0]._replace(operation="update")], text).approved
    assert not review.bind(items, text.replace("銀色", "粉色")).approved
    assert not review.bind(items, text.replace("把", "阿文把")).approved
    assert not FactBindings(rows=[row, row]).bind(items, text).approved


def test_recheck_cannot_lend_another_person_the_first_speakers_value():
    from yining_agent.adjudication import FactBindings
    text = "同學阿雪喜歡詩集，我喜歡小說。"
    facts = [Claim("同學阿雪", "看書", "詩集", "add", ""), Claim("我", "看書", "小說", "add", "")]
    first = (0, "同學阿雪", "u0", "u0", False)
    second = (1, "我", "u1", "u1", True)
    assert FactBindings(rows=[first, second]).bind(facts, text).approved == [0, 1]
    assert not FactBindings(rows=[(1, "我", "u0", "u0", True)]).bind(facts, text).approved
    assert not FactBindings(rows=[(0, "我", "u0", "u0", True)]).bind(facts, text).approved


@pytest.mark.parametrize("ref, accepted", [(0, "u0"), ([0], "u0"), ("u0", "u0"),
                                          (False, ""), (-1, ""), ([0, 1], ""), (None, "")])
def test_all_input_review_paths_share_one_unit_type(ref, accepted):
    from yining_agent.adjudication import ClauseOwners, FactBindings
    main = paired(antecedents={"1": ref})
    links = ClauseOwners(links={"1": [1, ref, "我"]})
    check = FactBindings(rows=[(1, "我", 1, ref, True)])
    assert main.antecedents["1"] == links.links["1"][1] == check.rows[0][3] == accepted
