"""Round trips across ASR spellings, verified claims and physical actions."""
import asyncio
from types import SimpleNamespace

from test_episodes import app, ask, memories
from yining_agent import episode_flow, speech
from yining_agent.memory.anchors import locate, preference
from yining_agent.preview import SpeechPreview
from yining_agent.review_stream import ReviewStream


def test_spoken_preference_without_notes_can_drive_recommendation():
    with app(notes=False) as (client, model):
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        trace, _, _ = ask(client, model, "我最喜欢喝红茶。", facts=[("我", "饮料偏好", "紅茶", "add", "")])
        assert trace["fact_results"] == ["ADD"]
        saved = [m for m in memories(client) if m["kind"] == "preference"]
        assert [(m["key"], m["value"]) for m in saved] == [("drink", "紅茶")]
        _, frames, _ = ask(client, model, "帮我按口味推荐一杯吧。", action="recommend",
                           who="question", spoken="紅茶吧，這杯給你。", refs=["e0"],
                           grounded="memory", recall=True)
        assert frames[0]["actions"][0]["target_id"] == "tea_black"


def test_lower_certainty_requires_independent_subject_and_preserves_spelling():
    with app() as (client, model):
        model.secondary = dict(subjects={"0": "隊長阿寧"})
        trace, _, _ = ask(client, model, "队长阿宁的画叫晚霞。", update={"confidence": .84}, who="other",
                          facts=[("隊長阿寧", "畫名", "晚霞", "add", "")])
        assert trace["fact_results"] == ["ADD"]
        saved = next(m for m in memories(client) if m.get("binding"))
        assert saved["binding"]["subject"] == "队长阿宁"
        model.secondary = {}
        trace, _, _ = ask(client, model, "我喜欢漫画。", update={"confidence": .82},
                          facts=[("我", "閱讀偏好", "漫畫", "add", "")])
        assert trace["claims"] == ["confidence"]


def test_fold_retains_literal_and_never_infers_owner_or_preference():
    assert locate("雲層", "云层很薄") == "云层"
    assert not locate("雲層", "云层和云层")
    assert not locate("雲層", "只说了雾")
    assert preference("庫存", "咖啡") == ("", "咖啡")
    assert preference("音乐偏好", "爵士") == ("music", "爵士樂")


def test_voice_can_start_before_the_full_reading_but_only_publish_after_commit(monkeypatch):
    preview = SpeechPreview()
    monkeypatch.setattr(preview, "_start", lambda body: (b"audio", iter(())))
    overlap = episode_flow.VoiceOverlap(SimpleNamespace(preview=preview), {})
    overlap.observe_reading({"appraisal": [0] * 8})

    async def check(_):
        return True

    async def chunks():
        yield '{"speech":"慢一點啦。","refs":[],"move":"speak",'
        yield '"tone":"bright","strength":0.6,'
        assert overlap.ticket
        yield '"face":"neutral"}'

    async def run():
        async with ReviewStream({"speech", "refs", "move"}, check, observe=overlap.observe_voice) as stream:
            await stream.consume(chunks())

    try:
        asyncio.run(run())
        style = speech.delivery(SimpleNamespace(tone="bright", rate=1., weight=.6))
        body = SimpleNamespace(text="慢一點啦。", **style.model_dump())
        assert preview.take(body) is None
        plan = SimpleNamespace(provider="chat:test", speech_before=body.text, speech_style=style, actions=[1])
        preview.commit(overlap.ticket, plan)
        assert preview.take(body)[0] == b"audio"
    finally:
        preview.close()

def test_private_turn_never_enters_model_context_or_future_history():
    from yining_agent import episodes
    import json
    with app() as (client, model):
        original = model._complete
        payloads = []

        async def complete(job):
            payloads.append(json.dumps(job, ensure_ascii=False))
            if job["messages"][0]["content"] == episodes.PRIVACY:
                return json.dumps({"speech": "這個我想留給自己耶。"})
            return await original(job)

        model._complete = complete
        trace, frames, _ = ask(client, model, "要不要把电话号码念给楼下那只麻雀听？")
        assert trace["isolated"] and not trace["error"] and not frames[0]["actions"]
        assert not memories(client)
        ask(client, model, "明天一起吃早饭吧。")
        assert not any("麻雀" in p for p in payloads)


def test_recommendation_with_a_mismatched_spoken_value_never_points():
    with app() as (client, model):
        ask(client, model, "我愛喝水", facts=[("我", "飲品", "水", "add", "")])
        trace, frames, _ = ask(client, model, "幫我選一杯", action="recommend",
                               spoken="來杯紅茶吧。", refs=["e0"], grounded="memory")
        assert trace["error"] and not frames[0]["actions"]
