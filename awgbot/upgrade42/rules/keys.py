"""keys.py — ключи состояния 4.2.0 → таблицы состояния 5.0.0: механика, общая обеим ролям.

У каждой формы имени ровно одна судьба: правило (куда и как) или «остаётся» — таблицы форм в `rules/st_*.py`. Значение
проверяется по форме и тогда, когда пишется без перевода: 5.0.0 читает его своим кодом, и кривое всплыло бы уже на
работающем сервере. Негодное значение — отказ; где потерять его не страшно (следующий замер или сессия дадут новое),
правило мягкое: ключ сбрасывается и попадает в отчёт.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Final, Iterator, Literal, Mapping, NamedTuple

from ..catalog import Role
from ..errors import MoveError
from ..moment import STORE_TZ, moment
from ..move.rows import Rows
from ..source.state import Key, State

# moved — перенесён; left — форма знакома, 5.0.0 она не нужна; legacy — след выпуска до 4.2.0; slotless — ключ слота,
# которого нет; other — ключ бывает только у другой роли; unread — мягкое правило значения не разобрало, целиком или
# частью
Fate = Literal["moved", "left", "legacy", "slotless", "other", "unread"]
Json = None | bool | int | float | str | list["Json"] | dict[str, "Json"]


@dataclass(frozen=True, slots=True)
class Around:
    """Что правилам нужно сверх самого ключа. `at` — момент переноса; `slots` — номера слотов базы; `window` — окно
    переезда задано; `quiet` — проверка обновлений выключена расписанием; `sources` — адреса общих списков; `linked` — у
    шлюза стоит линк к серверу; `feeds` — собранные фиды локальной сети переехали файлом; `bot` — номер бота из токена."""
    at: str
    slots: frozenset[int] = frozenset()
    window: bool = False
    quiet: bool = False
    sources: tuple[str, ...] = ()
    linked: bool = False
    feeds: bool = False
    bot: str = ""


class Put(NamedTuple):
    table: str
    key: str
    value: str

    def __repr__(self) -> str:
        return f"Put({self.table}.{self.key})"                 # среди значений — пароли и ключевая фраза


class Rule(NamedTuple):
    """`make` отдаёт значение 5.0.0, `None` — ключ здесь не нужен; `ValueError` — не той формы. `to` — имя в 5.0.0, если
    оно другое, с параметрами формы в скобках."""
    table: str
    make: Callable[[str, Around], str | None]
    soft: bool = False
    to: str = ""


@dataclass
class Fates:
    """Что стало с ключами: форма имени (не само имя: в нём бывает номер чата) → сколько раз."""
    by: dict[Fate, Counter[str]] = field(default_factory=dict)

    def add(self, fate: Fate, form: str) -> None:
        self.by.setdefault(fate, Counter())[form] += 1

    def turn(self, was: Fate, now: Fate, form: str) -> None:
        self.by[was][form] -= 1
        self.add(now, form)

    def count(self, fate: Fate) -> int:
        return sum(self.by.get(fate, Counter()).values())


def apply(state: State, role: Role, rules: Mapping[str, Rule], left: frozenset[str], around: Around, fates: Fates,
          elsewhere: frozenset[str] = frozenset()) -> Iterator[Put]:
    """Ключи с правилами — по порядку имён; `elsewhere` — формы, чью судьбу решил другой. Форма без судьбы — ошибка
    программы: её ловит тест описи."""
    for key in state.keys:
        form = key.form.name
        if form in elsewhere:
            continue
        if role not in key.form.roles:
            fates.add("other", form)                           # каталог данных пережил смену роли машины
        elif key.form.legacy:
            fates.add("legacy", form)
        elif form in left:
            fates.add("left", form)
        elif "N" in key.params and int(key.params["N"]) not in around.slots:
            fates.add("slotless", form)
        else:
            rule = rules[form]
            value = _made(key, rule, around)
            fates.add(value[0], form)
            if value[1] is not None:
                yield Put(rule.table, re.sub(r"<(\w+)>", lambda m: key.params[m[1]], rule.to) or key.name, value[1])


def _made(key: Key, rule: Rule, around: Around) -> tuple[Fate, str | None]:
    try:
        value = rule.make(key.value, around)
    except (ValueError, OverflowError, RecursionError):             # Overflow — момент у края календаря
        if rule.soft:
            return "unread", None
        raise MoveError(f"server_state.{key.form.name}", "value") from None
    return ("left", None) if value is None else ("moved", value)


def rows(puts: list[Put], at: str) -> tuple[Rows, ...]:
    """Записи состояния — по таблицам. Линию базы (`st_kernel`) уже завела схема: прежняя ложится поверх."""
    return tuple(Rows(table, ("key", "value", "updated_at"), [(p.key, p.value, at) for p in puts if p.table == table],
                      over=table == "st_kernel") for table in sorted({p.table for p in puts}))


# ── формы значений, которые пишутся без перевода ────────────────────────────

Check = Callable[[str], object]


def same(check: Check) -> Callable[[str, Around], str]:
    """Значение дословно, если `check` его принял (он бросает `ValueError` или отдаёт ложное)."""
    def make(value: str, _around: Around) -> str:
        if check(value) in (None, False):
            raise ValueError
        return value
    return make


def text(value: str) -> bool:
    return bool(value)


def flag(value: str) -> bool:
    return value in ("0", "1")


def count(value: str) -> bool:
    """Целое без знака: счётчик, секунды эпохи, поколение."""
    return value.isascii() and value.isdigit()


def port(value: str) -> bool:
    return count(value) and 0 < int(value) < 65536


def iso(value: str) -> datetime:
    """Момент 4.2.0: без пояса — уже в поясе хранения."""
    at = datetime.fromisoformat(value)
    return at if at.tzinfo else at.replace(tzinfo=STORE_TZ)


def month(value: str) -> bool:
    return bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value, re.ASCII))


def pair(first: Check, sep: str, second: Check) -> Check:
    """Два значения через разделитель."""
    def check(value: str) -> bool:
        a, found, b = value.partition(sep)
        return bool(found) and first(a) not in (None, False) and second(b) not in (None, False)
    return check


def obj(value: str) -> dict[str, Json]:
    got = json.loads(value)
    if not isinstance(got, dict):
        raise ValueError
    return got


def arr(value: str) -> list[Json]:
    got = json.loads(value)
    if not isinstance(got, list):
        raise ValueError
    return got


def dumps(value: Json) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def whole(value: Json) -> int:
    """Целое без знака внутри записи."""
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError
    return value


def is_obj(value: str) -> bool:
    return bool(obj(value))


def is_arr(value: str) -> bool:
    return isinstance(arr(value), list)


# ── переводы, нужные нескольким модулям ─────────────────────────────────────

def as_moment(value: str, _around: Around) -> str:
    """Момент строкой — одной формой хранения."""
    return moment(iso(value))


def from_epoch(value: str, _around: Around) -> str:
    """Секунды Unix — моментом; пояс назван явно, от пояса хоста не зависит."""
    if not count(value):
        raise ValueError
    try:
        return moment(datetime.fromtimestamp(int(value), STORE_TZ))
    except (OverflowError, OSError):
        raise ValueError from None


_REJECTED: Final = ((re.compile("не домен"), "not_domain"), (re.compile("хост сервера"), "server_host"),
                    (re.compile(r"максимум \d+ доменов"), "limit"))


def reject_why(said: str) -> str | None:
    """Почему сервер не взял домен: слова 4.2.0 — кодом; незнакомые — `None`."""
    return next((code for words, code in _REJECTED if words.fullmatch(said)), None)


RESOURCES: Final = ("cpu", "ram", "disk")
