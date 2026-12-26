"""inbound.py — вход по SSH на хост, общий у сервера и шлюза: разбор введённого, запись фильтра, списка и порта и их отказы
словами. Договор один (`firewall.api.Inbound`, `sshaccess.api.Api`), исполняет его агент сервера или агент шлюза: функции
получают готовые заглушки `firewall` и `sshaccess` и не знают, чьи они.

Бот ничего не «чинит» за агента и не повторяет действие сам: отказ сказан словами или уходит вызывающему. Границы
ввода — пустота, число записей и длина по объявлению списка; форму записи решает агент. «убрать» берёт номер адреса и
его метку: список с показа сдвинулся — ничего не убираем наугад.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any, Final, get_args

from awgbot.agent.firewall.model import (ABSENT, APPLYING, ENTRY, LAST_ADDRESS, NO_ADDRESS, NO_PLUMBING, OLD_PLUMBING,
                                         PORT_DRIFT, SSH_PORT, TIMEOUT, Added, Entries, Entry)
from awgbot.agent.sshaccess.model import FOREIGN_OWNER, KIND, PORT_TAKEN, SAME, SSHD_DOWN, PortFact
from awgbot.agent.sshaccess.model import SSHD as SSHD_REFUSED
from awgbot.bot import errors
from awgbot.bot.inputs import parse_uint
from awgbot.bot.keyboards.common import entry_at, entry_tag
from awgbot.bot.settings import section
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Max, Port
from awgbot.render.settings import fw as words
from awgbot.render.settings import terms

SSHD: Final = "sshd"                     # `unavailable{why}` включения: порт sshd не узнан


def _most(tp: Any) -> int:
    return next(a.n for a in get_args(tp)[1:] if isinstance(a, Max))


MOST: Final = _most(Entries)             # записей за раз
LONGEST: Final = _most(Entry)            # знаков в записи


class Refused(Exception):
    """Отказ агента, у которого есть слова: текст — они."""


@dataclass(frozen=True)
class Gone:
    """Адрес убран; `applied` — таблица уже по новому списку."""
    entry: str
    applied: bool


def changing(e: RemoteError) -> bool:
    """Идёт смена порта: фильтр и список ждут её конца."""
    return e.name == "busy" and e.data.get("why") == "job" and e.data.get("kind") == KIND


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, (list, tuple)) and value else value


# ── фильтр ───────────────────────────────────────────────────────────────────
async def put_filter(fw: Any, on: bool) -> str | None:
    """Ответ — слова исхода, когда записано, а таблица ещё прежняя; иначе `None`."""
    if on:
        await fw.enable()
        return None
    return None if (await fw.disable()).applied else words.OFF_LATER


# отказы `failed{why}`, которые даёт только шлюз: включение — перевыставлением обвязки
_PLUMBING: Final = {OLD_PLUMBING: words.OLD_PLUMBING, NO_PLUMBING: words.NO_PLUMBING}


def filter_refused(e: RemoteError) -> str | None:
    why = e.data.get("why")
    if changing(e):
        return words.BUSY
    if e.name == "busy" and why == APPLYING:
        return words.APPLYING
    if e.name == "failed" and why == TIMEOUT:
        return words.timed_out(bool(e.data.get("on")))
    if e.name == "failed" and why in _PLUMBING:
        return _PLUMBING[str(why)]
    if e.name == "unavailable" and why == SSHD:
        return words.SSHD_BLIND
    if e.name != "failed":
        return None
    if why == PORT_DRIFT:
        return words.drift_refused(_first(e.data.get("listening")), e.data.get("table"))
    return words.NO_ADDRESS if why == NO_ADDRESS else None


# ── список ───────────────────────────────────────────────────────────────────
def entries(text: str) -> list[str]:
    """Записи через пробелы, запятые и переводы строк, без повторов."""
    got = list(dict.fromkeys(text.replace(",", " ").split()))
    if not got:
        raise section.Bad(terms.EMPTY)
    if len(got) > MOST:
        raise section.Bad(words.too_many(MOST))
    if any(len(e) > LONGEST for e in got):
        raise section.Bad(terms.too_long(words.ENTRY_WHAT, LONGEST))
    return got


async def add(fw: Any, got: list[str]) -> Added:
    """Таблица по новому списку не встала — так и сказано: вход с нового адреса ещё закрыт."""
    added: Added = await fw.allow_add(got)
    if not added.applied:
        raise section.Shut(words.ADDED_LATER)
    return added


@dataclass(frozen=True)
class Taken:
    """Что из введённого видно в списке после добавления: `seen` — записи списка, где оно стоит само (и бывшее в нём);
    `covered` — (запись, сеть списка), в которую оно вошло; `fresh` — список пополнился."""
    seen: tuple[str, ...]
    covered: tuple[tuple[str, str], ...]
    fresh: bool


def _net(text: str) -> tuple[int, int, int] | None:
    """Запись сетью: (семейство, первый, последний адрес); имя — `None`."""
    try:
        n = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None
    return n.version, int(n.network_address), int(n.broadcast_address)


def taken(got: list[str], before: list[str], after: list[str]) -> Taken:
    """Введённое против списка до и после (`Added.entries`): запись, вошедшая в сеть списка (шлюз схлопывает
    пересекающиеся), названа с этой сетью. Принятое, которое записью списка не узнаётся (агент записал его по-своему),
    считается пополнением: агент его не отверг."""
    nets = [(a, n) for a in after if (n := _net(a)) is not None]
    names = {a.lower().rstrip("."): a for a in after if _net(a) is None}
    seen: list[str] = []
    covered: list[tuple[str, str]] = []
    fresh = False
    for e in got:
        n = _net(e)
        same = next((a for a, m in nets if m == n), None) if n else names.get(e.lower().rstrip("."))
        cover = next((a for a, m in nets if n and m[0] == n[0] and m[1] <= n[1] and n[2] <= m[2]), None)
        if same is not None:
            seen.append(same)
            fresh = fresh or same not in before
        elif cover is not None:
            covered.append((e, cover))
        else:
            fresh = True
    return Taken(tuple(seen), tuple(covered), fresh)


def entry_refused(e: RemoteError) -> str | None:
    if e.name != "failed" or e.data.get("why") != ENTRY:
        return None
    entry = str(e.data.get("entry") or "")
    return words.ipv6(entry) if e.data.get("shape") == "ipv6" else words.not_entry(entry)


async def remove(fw: Any, val: str) -> Gone | None:
    """Убрать адрес по данным кнопки (`entry_key`). `None` — списка, который видел человек, уже нет: номер вне списка,
    метка не та или адреса уже нет у агента; отказ со словами — `Refused`, прочие — как есть."""
    allow = (await fw.filter()).allow
    n, tag = entry_at(val)
    if not 0 <= n < len(allow) or entry_tag(allow[n]) != tag:
        return None
    gone = str(allow[n])
    try:
        removed = await fw.allow_remove([gone])
    except RemoteError as e:
        if errors.why(e) == ABSENT:
            return None
        said = words.LAST_ADDRESS if errors.why(e) == LAST_ADDRESS else words.BUSY if changing(e) else None
        if said is None:
            raise
        raise Refused(said) from None
    return Gone(gone, removed.applied)


# ── порт ─────────────────────────────────────────────────────────────────────
def port_number(text: str) -> int:
    lo, hi = SSH_PORT.limits.lo or 1, SSH_PORT.limits.hi or 65535
    got = parse_uint(text, lo, hi)
    if got is None:
        raise section.Bad(terms.bad_number(words.PORT_WHAT, lo, hi, ""))
    return got


async def put_port(ssh: Any, port: int) -> PortFact:
    """Отказ до приёма: тот же или занятый порт, идёт смена — ввод жив; конфигом владеет другая программа — вводить
    нечего. У шлюза смена кончается в вызове: sshd порт не принял — ввод жив (таблица возвращена), sshd не запущен —
    менять нечему. Прочие отказы — как есть."""
    try:
        got: PortFact = await ssh.port_change(Port(port))
    except RemoteError as e:
        why, d = e.data.get("why"), e.data
        if e.name == "failed" and why == FOREIGN_OWNER:
            raise section.Shut(words.FOREIGN) from None
        if e.name == "failed" and why == SAME:
            raise section.Bad(words.same(d.get("port") or port)) from None
        if e.name == "failed" and why == PORT_TAKEN:
            raise section.Bad(words.taken(d.get("port") or port, str(d.get("by") or ""))) from None
        if changing(e):
            raise section.Bad(words.BUSY) from None
        if e.name == "failed" and why == SSHD_REFUSED:
            raise section.Bad(words.SSHD_REFUSED) from None
        if e.name == "failed" and why == SSHD_DOWN:
            raise section.Shut(words.SSHD_STOPPED) from None
        raise
    return got


__all__ = ["Gone", "LONGEST", "MOST", "Refused", "SSHD", "Taken", "add", "changing", "entries", "entry_refused",
           "filter_refused", "port_number", "put_filter", "put_port", "remove", "taken"]
