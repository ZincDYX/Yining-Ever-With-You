"""Optional pronoun glosses for dialogue prompts, never evidence or actor labels."""
import re
from typing import Literal

from .memory.anchors import folded


# A quote, a reported utterance or a role change can switch the referent
# mid-sentence. Abstain for the whole turn rather than annotate fragments.
_SHIFT = re.compile(
    r"""[「」『』“”‘’《》〈〉"'：:\[\]【】\r\n]|转述|复述|转告|原话|台词|扮演|演戏|假扮|假装|"""
    r"说|讲|告诉|提到|表示|写道|写着|喊|叫道|答道|回复|转达|留言|"
    r"问(?![过了]?[你妳我](?:的|[，,]?(?:就|才|再)|[。！？!?]|$))"
)
_PRONOUN = re.compile(r"(?<![自忘本无唯迷])[我你妳][们們]?[俩倆]?")


def orientation(text: str, *, speaker: Literal["player", "yining"]) -> str:
    """Return the original with inline referents, or an empty string.

    A possessive still denotes its possessor, not the person doing the
    action. A plural includes the speaker or addressee without identifying
    any other member. The original must remain the only source of proof.
    """
    if not text or len(text) > 160 or _SHIFT.search(folded(text)):
        return ""
    first, second = {"player": ("玩家", "以寧"), "yining": ("以寧", "玩家")}[speaker]

    def gloss(match):
        word = match.group()
        role = first if word[0] == "我" else second
        return word + ("[含" if len(word) > 1 else "[") + role + "]"

    marked, count = _PRONOUN.subn(gloss, text)
    return marked if 0 < count <= 8 else ""


def same_wording(source: str, reply: str) -> bool:
    """Compare two already annotated clauses. This never certifies a claim.

    Only singular participant labels can align. Keep every other word
    including qualifiers, negation, questions and temporal expressions.
    """
    if not source or not reply or "[含" in source or "[含" in reply:
        return False

    def sides(text):
        aligned = re.sub(r"[我你妳](?=\[)", "", text)
        return re.sub(r"[，,\s]", "", folded(aligned)).rstrip("。.")

    return "[" in source and sides(source) == sides(reply)
