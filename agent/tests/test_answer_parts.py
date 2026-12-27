"""No dialogue-specific phrases have authority over the coverage check."""
import asyncio
import json

import pytest
from pydantic import ValidationError

from test_episodes import app, ask
from test_turn_proposal import plain
from yining_agent import adjudication, answer_parts, episode_flow, episodes, source_scope
from yining_agent.source_scope import SourceScope
from yining_agent.turn_proposal import PASSIVE


@pytest.mark.parametrize("text,parts,expected", [
    ("他借走了哪本？你还想看吗？", [("memory", "哪本"), ("feeling", "還想看嗎")], 2),
    ("先喝茶，吃点什么？", [("other", "吃点什么"), ("other", "吃点什么")], 0),
    ("你刚才看什么？", [("memory", "看什么"), ("other", "喜欢哪个")], 0),
    ("旧的是哪张，新的是哪张", [("memory", "旧的是哪张"), ("memory", "新的是哪张")], 2),
])
def test_obligations_must_be_anchored_to_the_player(text, parts, expected):
    scope = SourceScope(owner="unclear", presentation="unspecified", questions=parts).grounded(text)
    assert len(scope.questions) == expected
    assert all(quote in text for _, quote in scope.questions)


@pytest.mark.parametrize("spans,expected", [
    (["你没来", "很失望"], True),
    (["你沒來", "很失望"], True),
    (["你没来", "我就很失望"], True),
    (["你没来", "你没来"], False),
    (["你没来", "没来"], False),
    (["你没来", "我很开心"], False),
    (["你没来", "。"], False),
    (["你没来"], False),
])
def test_each_answer_needs_its_own_words(spans, expected):
    parts = [("memory", "哪件事"), ("feeling", "你怎么想")]
    assert answer_parts.complete(parts, spans, "我就很失望，因为你没来。") is expected


def test_no_ledger_evidence_cannot_erase_a_second_question_about_present_feelings():
    parts = [("memory", "我上次借的什么"), ("feeling", "你会紧张吗")]
    packet = dict(objective=dict(answerable=False, hide_premise=True), revision="仅承认不知道")
    answer_parts.revise(parts, packet)
    assert packet["objective"] == {"questions": parts}
    assert "仅承认不知道" not in packet["revision"]


def test_bad_anchor_does_not_silently_shrink_the_reviewed_question_set():
    with pytest.raises(ValidationError):
        SourceScope.model_validate_json(json.dumps(dict(
            owner="unclear", presentation="unspecified",
            questions=[["memory", "那本书呢"], ["feeling", "会生气吗"]]
        )), context=dict(player="那本书呢？还想看吗？"))


@pytest.mark.parametrize("parts,premise,expected", [
    ([("memory", "我的计划")], "", "other"),
    ([("feeling", "你的想法"), ("memory", "我的计划")], "", "other"),
    ([("memory", "我的计划")], "你小时候", "biography"),
    ([("memory", "我的计划"), ("setting", "你小时候")], "", "biography"),
    ([("memory", "不存在")], "", "biography"),
])
def test_question_parts_resolve_topic_only_with_full_coverage(parts, premise, expected):
    vote = SourceScope(owner="unclear", presentation="unspecified", questions=parts,
                       question="biography", premise=premise)
    assert vote.grounded("我问的是你的想法和我的计划，还是你小时候？").question == expected


def test_follow_up_can_see_confirmed_dialogue_without_reusing_its_authority(monkeypatch):
    turns = [dict(player="已经离开近期窗口", yining="不会提供。"),
             dict(player="把茶给我。", yining="好啊。", cut=True),
             dict(player="我有点难过。", yining="我也有点。", outcomes=["not a source"])]

    async def inspect(judge, prompt, view, schema, *args):
        assert view["topic"] == [["玩家", "我有点难过。"], ["以寧", "我也有点。"]]
        assert all("难过" not in part for part in view["source_units"].values())
        return schema(owner="player", owner_words="我", presentation="unspecified",
                      questions=[("feeling", "你呢")], disclosures=["u8"])

    monkeypatch.setattr(episode_flow, "audit", inspect)
    result = asyncio.run(episode_flow.read_source(None, "你呢？", {}, turns))
    assert result.questions == [("feeling", "你呢")]
    assert result.disclosures == [] and result.owner == "unclear"


@pytest.mark.parametrize("recovered", [False, True])
def test_failed_question_read_has_one_restricted_retry_without_action_permission(monkeypatch, recovered):
    calls = []
    trace = {}
    text = "把它翻过来，再说说你怎么看？"

    async def synthetic_review(judge, prompt, view, schema, *args):
        calls.append(schema)
        if not recovered or schema is SourceScope:
            raise asyncio.TimeoutError
        assert set(view) == {"player", "source_units"}
        return schema(question="other", questions=[("feeling", "你怎么看")])

    monkeypatch.setattr(episode_flow, "audit", synthetic_review)
    result = asyncio.run(episode_flow.read_source(None, text, trace))
    assert calls == [SourceScope, source_scope.QuestionScope]
    if recovered:
        assert result.presentation == "voice" and result.owner == "unclear"
        assert result.questions == [("feeling", "你怎么看")]
        assert trace["source_recovered"]
    else:
        assert not result and trace["coverage_unverified"]


def test_mixed_request_keeps_the_one_spoken_question_while_the_receipt_is_pending():
    scope = SourceScope(owner="player", presentation="show", questions=[("other", "想去哪")])
    request = scope.grounded("帮我打开灯，再告诉我明天想去哪？")
    assert request.questions == [("other", "想去哪")]
    assert not answer_parts.complete(request.questions, [], "灯打开了")
    assert answer_parts.complete(request.questions, ["公园"], "我想去公园")


def test_character_fact_has_its_own_owner_even_when_the_event_label_is_omitted():
    query = "你上学时学过什么乐器？"
    raw = SourceScope(owner="character", owner_words="你", presentation="unspecified")
    assert raw.grounded(query).question == "biography"
    assert raw.grounded("他们上学时学过什么乐器？").owner == "unclear"


def test_source_roles_are_independent_of_question_domain_and_operation():
    text = "帮我展示这张我姐姐最喜欢的画。"
    data = dict(question="other", owner="third_party", owner_words="我姐姐",
                presentation="request_display", veto_words="")
    vote = SourceScope.model_validate(data, context=dict(player=text)).grounded(text)
    assert (vote.owner, vote.question, vote.presentation) == ("other", "other", "show")
    for words in ("", "我的", "我", "我们班长"):
        with pytest.raises(ValidationError):
            SourceScope.model_validate(dict(data, owner_words=words), context=dict(player=text))
    with pytest.raises(ValidationError):
        SourceScope.model_validate_json(json.dumps(dict(data, owner="other", owner_words="我")),
                                        context=dict(player=text))


def test_missing_presentation_label_does_not_drop_a_question_beside_a_possible_action():
    source = SourceScope(owner="unclear", presentation="unspecified",
                         questions=[("feeling", "你担心吗")])
    assert source.grounded("走过去吧，你担心吗？").questions == source.questions


def test_setting_subtypes_do_not_discard_the_second_question():
    data = dict(owner="character", presentation="unspecified",
                questions=[["biography", "u0"], ["prop", "u1"]])
    result = SourceScope.model_validate_json(json.dumps(data), context=dict(player="你学过什么？琴是谁送的？"))
    assert result.questions == [("setting", "你学过什么"), ("setting", "琴是谁送的")]


@pytest.mark.parametrize("approve", [False, True])
@pytest.mark.parametrize("citation", ["u0", "u1", "u7"])
def test_elliptical_claim_needs_a_new_review_of_the_complete_sentence(approve, citation):
    with app() as (client, model):
        original = model._complete
        model.secondary = {"subjects": {"0": "我"}, "citations": {"0": citation}}

        async def audit(job):
            policy = job["messages"][0]["content"]
            result = await original(job)
            if policy.startswith(episodes.BOUNDARY + adjudication.INPUT) and not model.review_input["source_units"]:
                raw = json.loads(result)
                raw.pop("citations", None)
                return json.dumps(dict(raw, whole_source=approve))
            return result

        model._complete = audit
        trace, _, _ = ask(client, model, "我试过好几款，最中意的是藏青。",
                          facts=[("我", "衣服颜色", "藏青", "add", "")])
        assert trace["recovery"] == "sentence"
        assert trace["fact_results"] == (["ADD"] if approve else [])


@pytest.mark.parametrize("text", ["我选了棕色，舅舅选藏青。", "我不挑。最喜欢的是藏青。",
                                    "她讲：“我最喜欢的，是藏青。”", "我朋友参加了，最喜欢藏青。"])
def test_single_proposed_fact_does_not_override_ownership_or_sentence_boundaries(text):
    from types import SimpleNamespace
    from yining_agent.memory.proofs import needs_sentence_proof
    assert not needs_sentence_proof([SimpleNamespace(subject="我", value="藏青")], text)


def test_decorative_metadata_cannot_change_the_speech_or_authorize_new_refs():
    from yining_agent.interpret import performance
    from yining_agent.turn_proposal import Delivery
    draft = dict(speech="我先听你说。", refs=[], move="speak", tone="invalid", strength=4)
    result = performance(Delivery, draft)
    assert result.speech == draft["speech"] and not result.refs
    assert (result.movement, result.tone, result.strength) == ("stay", "still", 0.)
    for bad in (dict(move="other"), dict(refs="x"), dict(speech=None)):
        with pytest.raises(ValidationError):
            performance(Delivery, dict(draft, **bad))


def test_disputed_prohibition_cannot_be_converted_into_permission():
    text = "告诉我摆件在哪儿，别碰它。"
    data = dict(owner="unclear", presentation="explicit_veto", veto_words="别碰它")
    accepted = SourceScope.model_validate(data, context=dict(player=text))
    assert accepted.presentation == "voice"
    for change in (dict(veto_words="不要说"), dict(veto_words=""), dict(presentation="request_display")):
        with pytest.raises(ValidationError):
            SourceScope.model_validate(dict(data, **change), context=dict(player=text))


def test_unknown_verdict_on_a_nonrecall_question_still_needs_stance_check():
    from types import SimpleNamespace
    speech = SimpleNamespace(refs=[], history=[])
    assessment = adjudication.SpeechAudit(personal="none", life=[], roles="aligned", speech="ok",
                                          grounded="unknown", answers=[])
    read = SimpleNamespace(who="question", recall=False, select=[])
    assert adjudication.needs_stance_check("", assessment, speech, read, {})


@pytest.mark.parametrize("allowed", [True, False])
def test_nonexistent_memory_reference_cannot_block_an_independently_checked_admission(allowed):
    with app() as (client, model):
        reply = "我沒什麼把握耶。"
        original = model._complete
        model.stance = dict(stance="assertion", answerable=False, quote="上次在桥上拍过照。")
        model.secondary = dict(preference_request="recall")

        async def independent(job):
            policy = job["messages"][0]["content"]
            if policy.startswith(episodes.BOUNDARY + adjudication.ADMISSION):
                assert json.loads(job["messages"][-1]["content"]) == {"speech": reply}
                return json.dumps(dict(quote=reply, uncertainty_only=True, fact_free=allowed))
            raw = await original(job)
            if policy.startswith(episodes.BOUNDARY + adjudication.INPUT):
                return json.dumps({**json.loads(raw), "preference_request": "recall"})
            return raw

        model._complete = independent
        fake = plain("上次在桥上拍过照。")
        fake["delivery"]["refs"] = ["e4"]
        tr, frames, _ = ask(client, model, "我们上次在哪里拍的照片？", who="question", recall=True,
                            spoken=reply, update={**fake, "select": ["e4"]})
        assert tr.get("empty_lookup"), (tr.get("preference_request"), tr.get("reference_issues"),
                                        tr.get("route"), tr.get("event_check"), tr.get("review_attempts"))
        assert "玩家剛說" not in model.actor_input and not model.actor_input["evidence"]
        assert not frames[-1]["memory_refs"] and not frames[-1]["actions"]
        assert (frames[-1]["speech_before"] == reply) is allowed


@pytest.mark.parametrize("authorized", [False, True])
def test_repeated_unknown_can_only_be_reworded_in_isolation_and_must_be_reverified(monkeypatch, authorized):
    from yining_agent import working
    with app() as (client, model):
        old = "我没有把握。"
        # Only delivered lines enter the history. An in-flight draft can
        # disappear when its preliminary speech review is discarded.
        monkeypatch.setattr(working, "phrasing", lambda *_: ([working._compact(old)], []))
        new = "让我想想，我真记不太清了。"
        original = model._complete
        calls = []
        model.secondary = dict(preference_request="recall")

        async def generate(job):
            policy, payload = [m["content"] for m in job["messages"]]
            if policy.startswith(episodes.BOUNDARY + adjudication.ALTERNATIVES):
                assert json.loads(payload) == {}
                calls.append("isolated")
                return json.dumps(dict(options=[old, new]))
            if policy.startswith(episodes.BOUNDARY + adjudication.ADMISSION):
                chosen = json.loads(payload)["speech"]
                calls.append(chosen)
                return json.dumps(dict(quote=chosen, uncertainty_only=authorized, fact_free=authorized))
            return await original(job)

        model._complete = generate
        update = plain(old)
        tr, frames, _ = ask(client, model, "上回我们去过哪家影院？", who="question", spoken=old,
                            update=update, recall=True, grounded="unknown")
        assert tr.get("admission_revision") == "form", (calls, tr.get("empty_lookup"), tr.get("error"))
        assert calls[-2:] == ["isolated", new]
        assert not frames[-1]["actions"] and not frames[-1]["memory_refs"]
        assert (frames[-1]["speech_before"] == new) is authorized


@pytest.mark.parametrize("fixed", [True, False])
def test_ok_vote_cannot_approve_an_omission_or_publish_discarded_draft(fixed):
    with app() as (client, model):
        question = "你现在紧张吗？那你想做什么？"
        first = "有一点紧张。"
        second = "嗯，有点紧张。我想吹吹风。"
        model.source_vote = dict(owner="unclear", presentation="unspecified",
                                 questions=[["feeling","紧张吗"], ["other","想做什么"]])
        original = model._complete

        async def judge(job):
            policy = job["messages"][0]["content"]
            if policy.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                view = json.loads(job["messages"][-1]["content"])
                assert len(view["questions"]) == 2
                words = view["以寧草稿"]["speech"]
                spans = ["有点紧张", "吹吹风"] if fixed and words == second else ["紧张", ""]
                result = dict(speech="ok", roles="aligned", grounded="present", answers=[],
                              life=[], personal="current", answer_spans=spans)
                if PASSIVE in policy:
                    result.update(passive=True, coherent=True)
                return json.dumps(result)
            return await original(job)

        model._complete = judge
        trace, frames, _ = ask(client, model, question, who="question", update=plain(first), spoken=second)
        assert trace["coverage_checks"] == [False, fixed]
        assert trace["review_attempts"][0]["reason"] == "answer_parts"
        assert model.actor_input["objective"]["questions"] == model.source_vote["questions"]
        assert not any(first in str(frame) for frame in frames)
        assert not frames[-1]["actions"] and not frames[-1]["memory_refs"]
        assert (frames[-1]["speech_before"] == second) is fixed
        assert bool(trace["error"]) is not fixed
        assert "吹吹风" not in str(trace["coverage_checks"])
