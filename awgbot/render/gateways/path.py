"""path.py — слова «🔎 Проверить путь»: вывод одной строкой, что делать, прочие непрошедшие слои, прошедшие — свёрнуто.

Слои — снизу вверх, как их проверил сервер: первый непрошедший и есть место поломки, его и называет вывод; прочее после
него — следствие. Коды — договор доступа (`routing.model`: `CheckCode`, `CheckWhy`), полноту слов сверяет тест. Имена и
числа приходят с хоста, экранируются здесь.

Личные списки — одной строкой: сколько их и сколько пока без адресов. Адреса появляются, когда сайт из списка открывают,
— пустой личный список не поломка и на вывод не влияет.
"""
from __future__ import annotations

import html
from collections.abc import Callable, Mapping, Sequence
from typing import Final, Protocol

from awgbot.proto.types import Moment
from awgbot.render import chat
from awgbot.render.clock import Clock
from awgbot.render.gateways.terms import REFRESH
from awgbot.render.remarks import routing_layer
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import num
from awgbot.render.timeutil.fmt import age_short


class Nums(Protocol):
    @property
    def age(self) -> int | None: ...
    @property
    def count(self) -> int | None: ...
    @property
    def devices(self) -> int | None: ...
    @property
    def grown(self) -> int | None: ...
    @property
    def ms(self) -> int | None: ...


class Names(Protocol):
    @property
    def code(self) -> str | None: ...
    @property
    def layer(self) -> str | None: ...
    @property
    def net(self) -> str | None: ...
    @property
    def op(self) -> str | None: ...


class Check(Protocol):
    """Проверка слоя, как её отдаёт сервер: код, исход, причина, названное."""
    @property
    def code(self) -> str: ...
    @property
    def outcome(self) -> str: ...
    @property
    def why(self) -> str | None: ...
    @property
    def nums(self) -> Nums: ...
    @property
    def names(self) -> Names: ...


STEP: Final = "Проверка пути"
TITLE: Final = "🔎 Путь РФ-доступа"
FINE: Final = "🟢 в порядке"
UNANSWERED: Final = "🟡 проверка не ответила вовремя"
GATEWAY: Final = "🛰 Шлюз"
OWN: Final = "Личные списки"
PASSED: Final = "✅ Прошли проверку"
CUT: Final = "Слои выше не проверялись"
MARKS: Final[Mapping[str, str]] = {"ok": "🟢", "warn": "🟡", "fail": "🔴", "unknown": "⚪"}
# слой по коду проверки, снизу вверх
LAYERS: Final[Mapping[str, str]] = {
    "link": "Линк на сервере",
    "selfcheck": "Обвязка сервера",
    "handshake": "Связь со шлюзом",
    "table_route": "Маршрут к шлюзу",
    "rule": "Правило маршрута",
    "clamp": "Размер пакетов",
    "probe": "Выход в интернет",
    "hook": "Отбор трафика",
    "base_set": "Общий список",
    "set": "Общий список",
    "acct": "Учёт трафика",
}


def _age(c: Check) -> str:
    return "" if c.nums.age is None else f" {age_short(c.nums.age)} назад"


def _silent(c: Check) -> str:
    """Служба хоста не ответила: чем спросили и кодом — по ним ищут строку в журнале."""
    asked = " · ".join(html.escape(x, quote=False) for x in (c.names.op, c.names.code) if x)
    return chat.HOST_SILENT[0].lower() + chat.HOST_SILENT[1:] + (f": <code>{asked}</code>" if asked else "")


# почему слой не прошёл
WHY: Final[Mapping[str, Callable[[Check], str]]] = {
    "asleep": lambda c: "не поднят",
    "selfcheck": lambda c: html.escape(routing_layer(c.names.layer or "", c.names.net or ""), quote=False),
    "no_peer": lambda c: "связи ещё не было",
    "stale": lambda c: f"последний ответ{_age(c)}",
    "missing": lambda c: "нет",
    "slow": lambda c: f"медленно: {num(c.nums.ms)} мс",
    "no_policy": lambda c: "не проверить: нет маршрута или правила",
    "path": lambda c: "шлюз отвечает, но в интернет не выпускает",
    "down": lambda c: "шлюз не отвечает",
    "off": lambda c: "снят — трафик идёт мимо шлюзов",
    "empty": lambda c: "адресов пока нет",
    "no_table": lambda c: "счётчиков нет",
    "rules": lambda c: "счётчики неполные",
    "core": _silent,
}
_ITSELF: Final = ("Сервер ставит это сам за несколько минут. Не появилось — причина в журнале: "
                  "`journalctl -u awg-agent -n 50`")
_GATEWAY: Final = "Проверь, что шлюз включён и у него есть интернет, затем открой его карточку — там «🩺 Здоровье»"
_LISTS: Final = "Адреса появляются, когда сайт из списка открывают через VPN. Не появляются — обнови списки в «Параметрах»"
_COUNT: Final = "На сам доступ не влияет: сервер перепишет счётчики при ближайшем опросе трафика"
# что делать — по слою и причине; слоя с причиной здесь нет — по одной причине
ADVICE: Final[Mapping[str, str]] = {
    "asleep": "РФ-доступ не поднят на сервере — вернись в «Шлюзы», там сказано, чего он ждёт",
    "selfcheck": "Исправь это на сервере и проверь ещё раз",
    "no_peer": _GATEWAY,
    "stale": _GATEWAY,
    "missing": _ITSELF,
    "slow": "Доступ работает, но сайты открываются медленно: проверь интернет шлюза и его нагрузку",
    "no_policy": _ITSELF,
    "path": "Проверь интернет у самого шлюза: линк до сервера цел",
    "down": _GATEWAY,
    "off": "Так бывает, пока ни один шлюз не отвечает или РФ-доступ выключен: российские сервисы открываются с "
           "зарубежного адреса. Шлюз ответит — сервер включит отбор сам",
    "empty": _LISTS,
    "no_table": _COUNT,
    "rules": _COUNT,
    "core": "Проверь службу хоста на сервере: `systemctl status awg-core`",
}


def _fine(c: Check) -> str:
    """Прошедший слой: число, если оно что-то говорит."""
    if c.code == "handshake" and c.nums.age is not None:
        return f"ответ{_age(c)}"
    if c.code == "probe" and c.nums.ms is not None:
        return f"{num(c.nums.ms)} мс"
    if c.code == "set" and c.nums.count is not None:
        return f"адресов: {num(c.nums.count)}"
    if c.code == "acct" and c.nums.grown is not None:
        return "трафик идёт" if c.nums.grown else "сейчас трафика нет"
    return "в порядке"


def note(c: Check) -> str:
    return _fine(c) if c.why is None else WHY[c.why](c)


def line(c: Check) -> tuple[str, str]:
    return f"{MARKS[c.outcome]} {LAYERS[c.code]}", note(c)


def own(total: int, empty: int) -> tuple[str, str]:
    """Личные списки сводно: `empty` — у скольких адресов пока нет."""
    return f"{MARKS['ok']} {OWN}", num(total) + (f" · пока без адресов: {num(empty)}" if empty else "")


def verdict(worst: Check | None) -> str:
    """Вывод: слой, с которого начинать."""
    if worst is None:
        return FINE
    if worst.outcome == "unknown":
        return f"{MARKS['unknown']} не узнать: {_silent(worst)}"
    return f"{MARKS[worst.outcome]} {LAYERS[worst.code]}: {note(worst)}"


def advice(worst: Check | None) -> str:
    """Что делать со слоем вывода."""
    return "" if worst is None or worst.why is None else rich.para(_code(ADVICE[worst.why]))


def _code(text: str) -> str:
    """Команда в словах — между `…`."""
    parts = text.split("`")
    return "".join(f"<code>{p}</code>" if i % 2 else p for i, p in enumerate(parts))


def page(top: str, said: str, gateway: str, *blocks: str) -> str:
    """`gateway` — шлюз, чей путь проверен (слово-дверь); несущего нет — пусто."""
    head = [(f"<b>{TITLE}</b>", said), *([(GATEWAY, gateway)] if gateway else [])]
    return "".join([top, rich.facts(head), *blocks])


def passed(rows: Sequence[tuple[str, str]]) -> str:
    """Прошедшие слои — свёрнуто: на виду только то, что чинить."""
    return rich.fold(f"{PASSED}: {len(rows)}", rich.facts(rows)) if rows else ""


def foot(clock: Clock, at: Moment, refresh: str) -> str:
    return rich.foot(f"проверено {clock.tg_r(at)} {refresh}")


__all__ = ["ADVICE", "CUT", "Check", "FINE", "GATEWAY", "LAYERS", "MARKS", "OWN", "PASSED", "REFRESH", "STEP",
           "TITLE", "UNANSWERED", "WHY", "advice", "foot", "line", "note", "own", "page", "passed", "verdict"]
