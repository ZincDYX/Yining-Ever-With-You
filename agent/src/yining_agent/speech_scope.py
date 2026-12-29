"""One independent, restricted review of an utterance and its questions.

The actor never supplies the critic's question list, owner, intended action,
candidate facts, appraisal or evidence choices. A positive decision only
permits speech. The regular blind input audit owns all state transitions.
"""
import asyncio
import json
import re
from time import perf_counter

import httpx

from . import adjudication, answer_parts, episodes, oral, source_scope
from .memory.anchors import folded, locate
from .memory.continuations import CONTINUATION_PROMPT
from .memory.facts import family_role
from .memory.proofs import source_units
from .memory.subjects import possessive_spans
from .model_request import RequestBudget, request
from .review_contracts import IMMEDIATE, ImmediateVote


SCOPE = """
獨立核對一段候選口語。以寧是說話的女友，玩家是她的戀人。先只根據玩家原話和 source_units 判定問題、歸屬與陳述，草稿不得補造問題或證據。
若需要操作、角色身世或物品來歷、承諾、隱私、改變記錄或處理感情事件，回 {"defer":true} 由專項複核。
其餘只輸出單一扁平 JSON，不加解釋，以下鍵均要有：
{"owner":"unclear","owner_words":"","subjects":[],"questions":[],"disclosures":[],"period":"current","personal":"none","life":[],"answers":[],"roles":"aligned","grounded":"present","speech":"ok","request":"none","answer_spans":[],"independent":true}
owner 指所問資料的持有人 player/third_party/mixed/unclear。owner_words 是原話中的所有者。多人時 subjects 摘錄各人原稱，所有格的我不能算兩人。只陳述或問心情時用 unclear。
disclosures 僅填本輪直接新告知、原話支持的持久事實所屬 u 編號；不可從假設、提問、轉述和推測得出。
逐句檢查草稿。一人稱是以寧，二人稱是玩家。角色或行為主客倒置 roles=swapped。不得把感情、猜想、指向或動作意圖說成發生過的事。
只用 evidence 核對跨日事實及有效版本，answers 填實際引用的 e 編號，grounded=memory。舊版本不作現況；區分發生時和現在，不能挪用相對日期。
當下感受只看 state，主觀表達 personal=current。回應剛聽到的事用 grounded=present，不用舊記錄。dialogue 只證明曾講過，不能當跨約會證據。
沒有依據只坦白不確定用 grounded=unknown，不得肯定或否認某事發生。不得杜撰人物生活史、所有權、動機或細節，即使出現在反問中。有虛構時 speech=unsupported。
answer_spans 對每一題按序填一個直接回答的 a 編號或互不重疊的最短完整答案原文，沒有提問用 []，漏答用 speech=missing。
speech 限 ok/unsupported/owner/time/ooc/echo/missing/premature。檢查整句，不准加猜測、冒認新事實、作操作承諾或聲稱動作已完成。
independent 表示單憑已知事實或當下感受便可安全開口。只有完整、無矛盾的當下回應或有依據的回憶才能給 true，其餘 false。
""" + CONTINUATION_PROMPT + answer_parts.EXTRACT


def projection(view):
    """Keep the original evidence, strip all authored anecdotes and actor hints."""
    line = view["以寧草稿"]
    scene = dict(view["scene"])
    scene["objects"] = [{k: v for k, v in item.items() if k not in ("canon", "background", "keepsake")}
                        for item in scene.get("objects", ())]
    character = {k: v for k, v in view["character"].items() if k in ("voice", "limits")}
    return dict(view, character=dict(character, life={}, life_keys=[]), scene=scene,
                以寧草稿=dict(speech=line["speech"], move=line["move"]),
                answer_units=answer_parts.indexed_answers(line["speech"]),
                source_units=source_units(view["玩家原話"]))


_QUOTED = re.compile(r'「[^」]*」|『[^』]*』|“[^”]*”|"[^"]*"')


def _possessor(phrase):
    # Return a point of view, not a person inferred from the noun.
    if len(phrase) < 2:
        return None
    if phrase.startswith("我"):
        return "self"
    if phrase.startswith(("你", "妳")):
        return "listener"
    return None


def _direct_holders(text):
    by_title = {}
    for phrase in possessive_spans(folded(text)):
        title = phrase[1:].removeprefix("的")
        by_title.setdefault(family_role(title) or title, set()).add(_possessor(phrase))
    return by_title


def holder_conflict(view, pairs=()):
    """A literal contradiction vetoes playback; agreement never grants it."""
    player = _QUOTED.sub(" ", view["玩家原話"])
    reply = _QUOTED.sub(" ", view["以寧草稿"]["speech"])
    for pair in pairs:
        source, spoken = locate(pair.source, player), locate(pair.reply, reply)
        if not source or not spoken:
            return True
        person = _possessor(source)
        if person and person == _possessor(spoken):
            # The two utterances have opposite speakers. Carrying over
            # the same first/second-person possessive changes the owner.
            return True
    # Old readers may omit the pair. Only contradict a single explicit
    # possessor; two people can legitimately use the same title.
    given, heard = _direct_holders(player), _direct_holders(reply)
    return any(len(owners) == 1 and owners & heard.get(title, set()) for title, owners in given.items())


def decode(raw, view):
    """Ground both sets of coordinates before a vote can reach the opening."""
    result = json.loads(raw)
    if not isinstance(result, dict) or "defer" in result:
        return None
    fields = {k: result.pop(k) for k in ("owner", "owner_words", "subjects", "questions", "disclosures",
                                        "continuations", "event_domain", "event_window", "targets") if k in result}
    if not {"owner", "questions", "disclosures"} <= fields.keys():
        return None
    player = view["玩家原話"]
    # An acknowledgement cites no ledger owner, time window or disclosure
    # units. Those dimensions belong exclusively to the blind input reader.
    # A malformed *question* must never collapse into this projection.
    acknowledgement = (fields["questions"] == [] and fields["owner"] != "character"
                       and not view["以寧草稿"]["refs"] and not result.get("answers")
                       and result.get("grounded") == "present" and not result.get("answer_spans")
                       and not result.get("answer_map") and "?" not in player and "？" not in player)
    if acknowledgement:
        result.pop("period", None)
        disclosure = bool(fields["disclosures"] or fields.get("continuations"))
        grounded = source_scope.SourceScope(owner="unclear", presentation="voice" if disclosure else "unspecified")
    else:
        if not fields["questions"]:
            return None
        scope = source_scope.SourceScope.model_validate(
            dict(fields, question="other", presentation="unspecified"), context={"player": player})
        grounded = scope.grounded(player)
        if (scope.owner != grounded.owner or scope.questions != grounded.questions
                or scope.disclosures or scope.continuations or scope.owner == "character"
                or any(kind not in ("memory", "feeling", "other") for kind, _ in scope.questions)):
            return None
    checked = answer_parts.review_view(grounded.questions, view)
    if checked.get("check_voices") or checked.get("無原話，不能還原所說內容"):
        return None
    vote = oral.Audit.model_validate(result, context=checked)
    if acknowledgement and holder_conflict(view):
        vote.roles, vote.speech, vote.independent = "swapped", "owner", False
    if (vote.execution or vote.scene_id or vote.request != "none"
            or vote.personal not in ("none", "current") or vote.life or vote._life_error):
        return None
    if vote.speech == "ok" and not oral.compatible(view, grounded, vote):
        vote.speech = "missing"
    return grounded, vote


def immediate_result(raw, view):
    """Convert only a unanimous present-tense vote. No actor-supplied authority."""
    verdict = ImmediateVote.model_validate_json(raw)
    if (verdict.scope == "other" or view["以寧草稿"]["refs"]
            or view["以寧草稿"]["move"] != "speak" or view.get("current_facts")
            or any(mark in view["玩家原話"] for mark in ("?", "？"))):
        return None
    scope = source_scope.SourceScope(owner="unclear",
                                     presentation="voice" if verdict.scope == "disclosure" else "unspecified")
    # Negative verdicts are final for these exact words. Do not ask a
    # second critic to approve a line that the first one rejected.
    if verdict.roles == "swapped" or holder_conflict(view, verdict.holders):
        issue = "owner"
    elif not verdict.supported:
        issue = "unsupported"
    elif not verdict.complete:
        issue = "missing"
    elif not verdict.independent:
        return None
    else:
        issue = "ok"
    roles = "swapped" if issue == "owner" else verdict.roles
    vote = oral.Audit.model_validate(dict(roles=roles, independent=issue == "ok", personal="current",
                                          speech=issue, grounded="present", answers=[], life=[]), context=view)
    return (scope, vote) if oral.compatible(view, scope, vote) else None


class FirstReview:
    """A one-shot rendezvous. An absent or withdrawn header takes the full path."""

    def __init__(self, opening):
        self.opening = opening
        self.ready = asyncio.Event()
        self.sealed = asyncio.Event()
        self.header = self.view = self.vote = None
        self.immediate = False
        self.withdrawn = False

    def withdraw(self):
        self.withdrawn = True
        self.finish()

    def route(self, route, raw, player, build_view, trace):
        """Schedule once on closed text. A route hint never grants permission."""
        if self.ready.is_set():
            return True
        if route != "present" or any(mark in player for mark in ("?", "？")):
            trace["speech_route"] = "full" if route != "evidence" else "evidence"
            self.finish()
            return True
        if not isinstance(raw, dict) or not {"speech", "refs", "move"} <= raw.keys():
            return False
        if (raw["refs"] != [] or raw["move"] != "speak" or not isinstance(raw["speech"], str)
                or not raw["speech"].strip() or len(raw["speech"]) > 135):
            trace["speech_route"] = "full"
            self.finish()
            return True
        self.immediate = True
        trace["speech_route"] = "present"
        self.offer(build_view({k: raw[k] for k in ("speech", "refs", "move")}))
        return True

    def offer(self, view):
        if self.immediate and self.ready.is_set():
            if self.view == view and not self.sealed.is_set():
                self.header = self.opening.header
            self.sealed.set()
            return
        if not self.ready.is_set():
            self.header = self.opening.header
            self.view = view
            self.ready.set()

    def finish(self, _=None):
        self.ready.set()
        self.sealed.set()

    def reuse(self, view):
        if self.view == view and self.current():
            return self.vote
        return None

    def current(self):
        if self.withdrawn:
            return False
        return self.header is not None and self.opening.header is self.header and not self.opening.closed

    def restrict(self, read):
        """Only the original header and the same proposed effect may still speak."""
        if (read.action != "none" or read.event != "none" or read.target or read.link
                or read.plan[0] != "none" or read.plan_execution or read.page != "none"
                or oral.requires_state(read.facts)):
            self.opening.closed = True

    def needs_blind(self, read, scope):
        # The joint reviewer saw the speech. It must not corroborate a
        # multi-clause fact, remove a veto, or support a version change.
        return self.vote is not None and (not self.current() or read.facts or scope.presentation == "voice")

    async def observe(self, judge, trace, fallback):
        await self.ready.wait()
        if self.view is None or self.withdrawn:
            return await fallback()
        start = perf_counter()
        prompt = episodes.BOUNDARY + (IMMEDIATE if self.immediate else SCOPE)
        if not self.immediate and any(e.get("status") == "superseded" for e in self.view["evidence"].values()):
            prompt += adjudication.VERSION_REVIEW
        try:
            data = projection(self.view)
            if self.immediate:
                # This reviewer can never select or corroborate an old fact.
                data = {k: data[k] for k in ("玩家原話", "以寧草稿", "character", "state", "dialogue", "player_profile")}
            raw = await request(judge, prompt, data, 192 if self.immediate else 400, stage="speech_review",
                                schema=ImmediateVote if self.immediate else None, window=RequestBudget(judge, attempts=1))
            pair = immediate_result(raw, self.view) if self.immediate else decode(raw, self.view)
        except (ValueError, httpx.NetworkError, httpx.RemoteProtocolError):
            pair = None
        finally:
            trace["speech_review_ms"] = round((perf_counter() - start) * 1000, 2)
        if self.immediate and pair:
            # A fast critic can finish first. No vote or source projection
            # escapes until an identical, independent header has arrived.
            await self.sealed.wait()
        if not pair or not self.current():
            trace["scope_review"] = "separate"
            return await fallback()
        scope, self.vote = pair
        trace.update(scope_review="shared", source_owner=scope.owner, question=scope.question,
                     question_count=len(scope.questions), presentation_request=scope.presentation)
        if scope.questions:
            trace["question_kinds"] = [kind for kind, _ in scope.questions]
        if self.vote.independent:
            self.opening.reviewed(self.view["以寧草稿"], self.vote, scope)
        return scope
