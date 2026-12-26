"""Versioned author content. Drafts, generated episodes and game saves do not belong here."""
import hashlib
import json
from contextvars import ContextVar
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, StrictInt, StrictStr, StringConstraints, model_validator

from .contracts import CATALOG, PERSONA, ROOT, SCENE, Character, Data, Id, Scenario, Session
from .memory import normalize

Line = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Note = Annotated[StrictStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]
Ending = Literal["warm", "quiet", "repair", "uneasy", "edge", "goodbye"]
NARRATIVE = {
    "invite", "door", "choice", "scene", "bio", "routine", "anchors", "past", "flaw",
    "meeting", "turning", "names", "weather", "layout", "drinks", "books", "lamp", "space",
    "voice", "lines", "gestures", "audio", "doubt", "conflict", "repair", "farewell",
    "evidence", "correction", "arc",
}
LINES = {"opening", "firstLine", "return", "fragile"}


def norm(value):
    return normalize(value).translate(str.maketrans(
        "灯盏台姐妈旧买热柠谁讲块吗长绿写别样给带点经细备问题几岁乡兴职业请来后识",
        "燈盞檯姊媽舊買熱檸誰講塊嗎長綠寫別樣給帶點經細備問題幾歲鄉興職業請來後識"
    )).replace(" ", "")


class DateSettings(Data):
    opening: Line
    firstLine: Line
    return_line: Line = Field(alias="return")
    fragile: Line
    linger: float = Field(ge=1, le=10)
    recovery: float = Field(gt=0, lt=1)
    edge: float
    farewell: float
    close: float
    kept: Line = "留在這裡｜後來，書架上只剩下一枚拆下來的鈴鐺。"
    endings: dict[Ending, Line]
    objects: dict[Id, tuple[Line, Line, Line, Line]]

    @model_validator(mode="after")
    def complete(self):
        if not 0 < self.farewell < self.edge < self.close < 1:
            raise ValueError("invalid ending order")
        if len(self.endings) != 6 or any(v.count("｜") != 1 or not 1 <= v.index("｜") <= 10
                                         or v.endswith("｜") for v in (*self.endings.values(), self.kept)):
            raise ValueError("each ending needs a title and a line")
        if not self.objects or not set(self.objects) <= set(CATALOG):
            raise ValueError("missing object")
        examples = [norm(x) for v in self.objects.values() for x in v[2:]]
        if len(set(examples)) != len(examples) or not all(examples):
            raise ValueError("recall phrases must be distinct")
        return self


DEFAULTS = DateSettings.model_validate_json((ROOT / "config/dates.json").read_bytes())


class Staging(Data):
    window_arrival: bool = False
    pages: tuple[Line, Line, Line] = (
        "末班車快來了，貓還沒決定要不要上車", "無字留白，修改版可能畫有貓腳印", "女孩與貓並排等車",
    )
    goodbye_unread: Line | None = None
    goodbye_read: Line | None = None


class StoryBook(Data):
    staging: Staging = Field(default_factory=Staging, exclude_if=lambda s: s == Staging())
    format: Literal["yining.canon.v1"]
    revision: StrictInt = Field(ge=0)
    finals: dict[Id, Note]

    @model_validator(mode="after")
    def verify(self):
        compile_book(self)
        return self


def compile_book(book: StoryBook):
    character = PERSONA.model_dump()
    scenario = SCENE.model_dump()
    game = DEFAULTS.model_dump(by_alias=True)
    for key, value in book.finals.items():
        if key in NARRATIVE:
            continue
        if key in ("day", "age", "home"):
            if key == "age" and (not value.isascii() or not value.isdecimal() or len(value) > 3):
                raise ValueError("invalid age")
            target = {"day": "occupation", "age": "age", "home": "hometown"}[key]
            character["identity"][target] = int(value) if key == "age" else value
        elif key == "duration":
            if value not in ("一年", "一周年", "一週年", "1年"):
                raise ValueError("the opening takes place on the first anniversary")
            scenario["relationship_duration"] = value
        elif key == "style":
            character["language"]["style"] += " " + value
        elif key in ("canon", "goals", "limits", "interests"):
            values = [v.strip() for v in value.splitlines() if v.strip()]
            if key == "canon":
                scenario["canonical_backstory"] = values
            elif key == "interests":
                character["interests"] = values
            else:
                character["boundaries" if key == "limits" else "goals"].extend(values)
        elif key in LINES:
            game[key] = value
        elif key.startswith("ending_") and key[7:] in game["endings"]:
            game["endings"][key[7:]] = value
        elif key.startswith("prop_") and key[5:] in game["objects"]:
            game["objects"][key[5:]] = [line.strip() for line in value.splitlines()]
        else:
            raise ValueError("private or unknown story field")
    return Character.model_validate(character), Scenario.model_validate(scenario), DateSettings.model_validate(game)


BOOK = StoryBook.model_validate_json((ROOT / "config/story.json").read_bytes())
HERO, SCENARIO, DATES = compile_book(BOOK)
ACTIVE = ContextVar("author_content", default=(BOOK, HERO, SCENARIO, DATES))


@lru_cache(maxsize=2)
def parse_content(data: bytes):
    book = StoryBook.model_validate_json(data)
    return (book, *compile_book(book))


def fingerprint(target):
    _, _, _, DATES = ACTIVE.get()
    payload = json.dumps(DATES.objects[target], ensure_ascii=False)
    return "prop_" + hashlib.sha256(payload.encode()).hexdigest()[:16]


AddressStyle = Literal["name", "repeat"]
Gender = Literal["", "female", "male", "nonbinary", "private"]
DisplayName = Annotated[StrictStr, StringConstraints(strip_whitespace=True, max_length=16,
                                                   pattern=r"^[\p{L}\p{M}\p{N}·・' -]*$")]


class DateCommand(Session):
    # Three independent dwell receipts. Turning directly to page 3 yields only bit 2.
    read_pages: StrictInt = Field(default=0, ge=0, le=7)
    day: StrictInt = Field(ge=0)
    command: Literal["start", "end", "next", "identify"]
    display_name: DisplayName = ""
    gender: Gender = ""
    address_style: AddressStyle = "name"

    @model_validator(mode="after")
    def valid_identity(self):
        if self.display_name and (not self.gender or not any(c.isalnum() for c in self.display_name)):
            raise ValueError("invalid_display_name")
        if self.address_style == "repeat" and (not self.display_name or not self.display_name[-1].isalpha()):
            raise ValueError("invalid_repeated_name")
        if self.command == "identify" and not self.gender:
            raise ValueError("missing_gender")
        if self.gender and self.command not in ("start", "identify"):
            raise ValueError("unexpected_identity")
        return self


class DateView(Data):
    address: DisplayName = ""
    address_style: AddressStyle = "name"
    display_name: DisplayName = ""
    gender: Gender = ""
    window_arrival: bool = False
    live_arrival: bool = False
    affinity: float = .5
    edition: Literal["original", "keep", "revise"] = "original"
    day: int
    phase: Literal["new", "playing", "ended", "finished"]
    opening: str
    line: str
    ending: str
    cinematic: bool = False
    emotion: str
    trust: float
    mood: float
    concern: float
    linger: float
    stories: int
    revision: int


class Heard(Session):
    turn_id: Id
    action_id: Id
