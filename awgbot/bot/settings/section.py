"""section.py — раздел настроек: что он читает, как рисуется, какие у него тумблеры и поля ввода. Экран раздела объявляет
себя (`declare`), а открыть, переключить и записать введённое умеют общие обработчики
(`handlers/admin/settings/values.py`): правила одни на все разделы.

Пишет раздел обычно ключ настройки; где за тумблером, вводом или выбором стоит своя операция агента (фильтр входа, порт),
раздел называет её сам (`put`), а кнопка всё равно несёт ключ, которым операция владеет.

Поле ввода проверяет слово дважды. Границы числа, пустоту и длину — здесь, по объявлению ключа: не прошедшее агенту не
уходит. Форму слова (адрес, имя, добавка) — владелец ключа у агента: второй проверки в боте нет, его отказ — код, слова
к нему — `Field.refused`.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Final, TypeVar

from awgbot.agent.settings.model import LONG, UNWRITABLE, Setting
from awgbot.bot import paging, screens
from awgbot.bot.agent import Link
from awgbot.bot.inputs import parse_uint
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.settings import values
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.settings import terms

Blocks = tuple[str, ...]
T = TypeVar("T")


class Bad(ValueError):
    """Введённое не годится; текст — слова переспроса."""


class Shut(Bad):
    """Вводить больше нечего: ввод закрыт, причина — слоем на разделе. Отказ — или записано, а стоит ещё не всё."""


# отказы записи словами: код `why` → слова, а где словам нужны данные отказа — разбор самого отказа (`None` — своих нет)
Refused = Mapping[str, str] | Callable[[RemoteError], str | None]
# что изменилось для показа вместе с записью (пояс): по данным обновления (с `db` и `link`) — дополнение к ним, с которым
# рисуется экран
After = Callable[[Mapping[str, Any]], Awaitable[Mapping[str, Any]]]
Marks = str | tuple[str, ...] | None


class Partly(Bad):
    """Записано не всё. `rows` — не принятое, строка на запись (HTML «`запись` — причина»), `title` — заголовок списка,
    в который уходит не поместившееся (простой текст), `marks` — подписи строк, где видно принятое."""

    def __init__(self, said: str, rows: Sequence[str], *, title: str, marks: Marks = None) -> None:
        super().__init__(said)
        self.rows: Final = tuple(rows)
        self.title: Final = title
        self.marks: Final = marks


@dataclass(frozen=True)
class Toggle:
    """Тумблер: `row` — подпись строки, `said` — чем его называет всплывашка (пусто — подписью), `asks` — отказ,
    который не отказ, а вопрос: код → блоки слоя вместе с кнопками; `put` — своя запись вместо ключа, `refused` — её
    отказы словами. Ответ `put` — слова исхода окном вместо всплывашки положения (записано, но не всё стоит, как
    сказано), `None` — исход обычный."""
    setting: Setting[bool]
    row: str
    said: str = ""
    asks: Mapping[str, Callable[[], Blocks]] = field(default_factory=dict)
    put: Callable[[Link, bool], Awaitable[str | None]] | None = None
    refused: Refused = field(default_factory=dict)


@dataclass(frozen=True)
class Field:
    """Поле ввода (приём — `bot/typed.py`): `row` — подпись строки с новым значением, `ask` — приглашение по прочитанному
    разделом, `parse` — введённое в значение (`Bad` — переспрос), `put` — запись; номер в ней — чьё поле: у раздела он всегда
    0. Отказывает и она: `Bad` — ввод жив, `Partly` — записано не всё, `Shut` — закрыт; ответ — подписи строк, которые
    подсветить вместо `row`. `refused` — отказы владельца ключа словами. `hide` — подпись кнопки «➕ …» раздела, которую ввод
    заменяет."""
    setting: Setting[Any]
    row: str
    ask: Callable[..., Blocks]
    parse: Callable[[str], Any]
    put: Callable[[Link, int, Any], Awaitable[Marks]]
    refused: Refused = field(default_factory=dict)
    after: After | None = None
    hide: str = ""


@dataclass(frozen=True)
class Pick:
    """Выбор из готовых значений: `words` — что кнопка вправе записать, `said` — всплывашка по прежнему и новому слову,
    `layer` — слой выбора по прочитанному разделом, вместе с рядами; без него выбирают прямо в строке. `asks` — как у
    `Toggle`."""
    setting: Setting[Any]
    row: str
    words: frozenset[str]
    said: Callable[[str, str], str]
    layer: Callable[..., Blocks] | None = None
    asks: Mapping[str, Callable[[], Blocks]] = field(default_factory=dict)
    refused: Refused = field(default_factory=dict)
    after: After | None = None


@dataclass(frozen=True)
class Section:
    """`sec` — раздел в данных кнопок, `kind` — вид реестра экранов; `seen` — чтения раздела, `parts` — экран по
    прочитанному и признаку «шлюзы есть», а у раздела с давностью (`dated`) — ещё и по часам показа события: «сколько
    назад» считается от момента нажатия, а не от часов процесса. Слой выбора и приглашение такого раздела часы получают
    тоже: метка пояса в них — та же, что на экране. Раздел со списком (`page` — имя списка у `paging`) получает
    номер запомненной страницы именем `page`; раздел с настройкой показа бота (`arrows`) — её положение из данных
    обновления именем `arrows`: она не ключ агента, и прочитанного раздела в ней нет. Раздел, чьё открытие делает
    больше чтения (`opens`: «Обновления» проверяют выпуски), открывает себя своим обработчиком, а не общим."""
    sec: str
    kind: str
    seen: Callable[[Link], Awaitable[Any]]
    parts: Callable[..., screens.Parts]
    toggles: tuple[Toggle, ...] = ()
    fields: tuple[Field, ...] = ()
    picks: tuple[Pick, ...] = ()
    dated: bool = False
    page: str = ""
    arrows: bool = False
    opens: bool = False


def _dated(s: Section, fn: Callable[..., T], clock: Clock | None, *args: Any) -> T:
    if not s.dated:
        return fn(*args)
    assert clock is not None
    return fn(*args, clock)


def draw(s: Section, seen: Any, gateways: bool, clock: Clock | None, place: Place | None,
         arrows: bool = False) -> screens.Parts:
    """Экран раздела по прочитанному; часы и `arrows` — из данных обновления (их кладёт вход), список — с той страницы,
    что запомнена для места показа."""
    parts = s.parts if not s.page else partial(s.parts, page=paging.page_of(place, s.page))
    if s.arrows:
        parts = partial(parts, arrows=arrows)
    return _dated(s, parts, clock, seen, gateways)


def layer(s: Section, p: Pick, seen: Any, clock: Clock | None) -> Blocks:
    """Слой выбора по прочитанному (и часам — у раздела с давностью)."""
    assert p.layer is not None
    return _dated(s, p.layer, clock, seen)


def prompt(s: Section, f: Field, seen: Any, clock: Clock | None) -> Blocks:
    """Приглашение к вводу по прочитанному (и часам — у раздела с давностью)."""
    return _dated(s, f.ask, clock, seen)


_SECTIONS: Final[dict[str, Section]] = {}


def declare(s: Section) -> Section:
    """Раздел — в перечень и в реестр экранов: туда возвращаются ввод, отмена и исход действия."""
    if s.sec in _SECTIONS:
        raise ValueError(s.sec)

    async def screen(_ref: int, *, link: Link, gateways: bool = False, clock: Clock | None = None,
                     place: Place | None = None, arrows: bool = False, **_: Any) -> screens.Parts:
        return draw(s, await s.seen(link), gateways, clock, place, arrows)

    screens.register(s.kind, screen, role=ADMIN)
    _SECTIONS[s.sec] = s
    return s


def of(sec: str) -> Section:
    return _SECTIONS[sec]


def known() -> frozenset[str]:
    return frozenset(_SECTIONS)


def plain() -> frozenset[str]:
    """Разделы, которые открывает общий обработчик."""
    return frozenset(sec for sec, s in _SECTIONS.items() if not s.opens)


def toggle(sec: str, key: str) -> Toggle | None:
    return next((t for t in of(sec).toggles if t.setting.key == key), None)


def entry(sec: str, key: str) -> Field | None:
    return next((f for f in of(sec).fields if f.setting.key == key), None)


def pick(sec: str, key: str) -> Pick | None:
    return next((p for p in of(sec).picks if p.setting.key == key), None)


def refusal(e: RemoteError, words: Refused) -> str | None:
    """Слова отказа записи; отказа среди известных нет — `None`: он уходит входу."""
    if callable(words):
        said = words(e)
        if said is not None:
            return said
        words = {}
    if e.name not in ("invalid", "failed"):
        return None
    code = str(e.data.get("why") or "")
    if code == UNWRITABLE:
        line = e.data.get("line")
        return terms.unwritable(str(e.data.get("file") or ""), line if isinstance(line, int) else 0)
    return words.get(code)


# ── виды полей ───────────────────────────────────────────────────────────────
def _put(s: Setting[Any]) -> Callable[[Link, int, Any], Awaitable[None]]:
    async def put(link: Link, _ref: int, word: Any) -> None:
        await values.put(link, s, str(word))
    return put


def _bounds(s: Setting[int]) -> tuple[int, int]:
    lo, hi = s.limits.lo, s.limits.hi
    if lo is None or hi is None:
        raise ValueError(s.key)
    return lo, hi


def stored(s: Setting[int]) -> Callable[[Any], int]:
    """Нынешнее значение у раздела, который читает одни ключи (`Values`)."""
    return lambda v: int(v.num(s))


def number(s: Setting[int], row: str, title: str, unit: str, now: Callable[[Any], int]) -> Field:
    """Целое в границах объявления; `now` — нынешнее значение из прочитанного разделом."""
    lo, hi = _bounds(s)

    def parse(text: str) -> int:
        got = parse_uint(text, lo, hi)
        if got is None:
            raise Bad(terms.bad_number(title, lo, hi, unit))
        return got
    return Field(s, row, lambda seen: terms.ask_number(title, now(seen), lo, hi, unit), parse, _put(s))


def hour(s: Setting[int], row: str, title: str, now: Callable[[Any], int]) -> Field:
    """Час суток."""
    lo, hi = _bounds(s)

    def parse(text: str) -> int:
        got = parse_uint(text, lo, hi)
        if got is None:
            raise Bad(terms.bad_hour(title))
        return got
    return Field(s, row, lambda seen: terms.ask_hour(title, now(seen)), parse, _put(s))


def word(s: Setting[str], row: str, what: str, ask: Callable[..., Blocks], refused: Mapping[str, str]) -> Field:
    """Слово не длиннее предела объявления; `what` — чем его называет переспрос о длине. Форму проверяет владелец
    ключа."""
    most = s.limits.max
    if most is None:
        raise ValueError(s.key)
    long = terms.too_long(what, most)

    def parse(text: str) -> str:
        if not text:
            raise Bad(terms.EMPTY)
        if len(text) > most:
            raise Bad(long)
        return text
    return Field(s, row, ask, parse, _put(s), {LONG: long, **refused})


__all__ = ["After", "Bad", "Blocks", "Field", "Marks", "Partly", "Pick", "Refused", "Section", "Shut", "Toggle", "declare", "draw",
           "entry", "hour", "known", "layer", "number", "of", "pick", "plain", "prompt", "refusal", "stored", "toggle", "word"]
