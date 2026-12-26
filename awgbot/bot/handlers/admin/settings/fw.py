"""fw.py — «🛡 SSH-доступ»: порт входа, фильтр снаружи и список адресов, которым он открыт.

Фильтр, список и порт названы ключами настроек, а пишут их свои операции агента (`firewall.enable`/`disable`,
`allow_add`/`allow_remove`, `sshaccess.port_change`): правила безопасности — у них. Бот ничего не «чинит» за агента и не
повторяет действие сам: отказ сказан словами или уходит входу. Порт меняет задание службы хоста: принято — в строке порта
«меняю», итог приходит событием.

Служба хоста молчит — экран открывается: порт таблицы и список адресов известны всегда, фильтр выключить и адрес добавить
можно и тогда. Чего не узнать, сказано словами, а не умолчанием: сколько устройств администратора, кто ведёт sshd_config
(тогда порта отсюда не сменить), какой порт слушает sshd.

«убрать» несёт номер адреса и его метку: список с показа сдвинулся — ничего не убираем наугад. Прочие действия
раздела прежних выпусков (таймер отката, финишеры порта) устарели: срока отката нет. Форму записей решает
агент; здесь — только пустота, число и длина по объявлению списка.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Final, get_args

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import (ABSENT, ALLOW, ENABLED, ENTRY, LAST_ADDRESS, NO_ADDRESS, PORT_DRIFT, SSH_PORT,
                                         Entries, Entry, Filter, HostTable, Resolved, Rivals)
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.sshaccess.model import FOREIGN_OWNER, KIND, PORT_TAKEN, SAME, PortFact, SshdOwner
from awgbot.bot import errors, outcome, paging, reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.inputs import parse_uint
from awgbot.bot.keyboards.common import entry_tag
from awgbot.bot.keyboards.settings import fw as fwkb
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Max, Port
from awgbot.render.settings import fw as words
from awgbot.render.settings import terms
from awgbot.render.textfmt.atoms import Toast

SEC: Final = kb.SSH
SSHD: Final = "sshd"                     # `unavailable{why}` включения: порт sshd не узнан


def _most(tp: Any) -> int:
    return next(a.n for a in get_args(tp)[1:] if isinstance(a, Max))


# строк списка на экране: выше раздел перестаёт помещаться в экран телефона — над списком таблица и пояснение
PER: Final = 5
MOST: Final = _most(Entries)             # записей за раз
LONGEST: Final = _most(Entry)            # знаков в записи


@dataclass(frozen=True)
class Seen:
    """`table`, `owner` — со слов службы хоста: `None` — не узнать."""
    filter: Filter
    port: PortFact
    resolved: Resolved
    rivals: Rivals
    table: HostTable | None
    owner: SshdOwner | None


def _fw(link: Link) -> Any:
    return link.of(firewall_api.Api, "firewall")


def _ssh(link: Link) -> Any:
    return link.of(sshaccess_api.Api, "sshaccess")


async def _seen(link: Link) -> Seen:
    fw = _fw(link)
    got, owner = await asyncio.gather(
        link.batch(fw.filter.call(), _ssh(link).port.call(), fw.resolved.call(), fw.rivals.call(), fw.table.call()),
        reads.tried(_ssh(link).owner()))
    filter_, port, resolved, rivals = reads.batch_ok(got[:4], "")
    return Seen(filter_, port, resolved, rivals, common.host(got[4]), common.host(owner))


def _kind(s: Seen) -> str | None:
    return None if s.owner is None else str(s.owner.kind)


def _port(s: Seen) -> str:
    p = s.port
    if p.change is not None:
        return words.changing(int(p.change.before), int(p.change.after))
    if _kind(s) == "none":                 # менять отсюда — только когда конфиг sshd ведёт бот и это известно
        return f"{p.table} · {kb.value(SEC, SSH_PORT, terms.EDIT)}"
    return words.port(int(p.table), _kind(s))


def _parts(s: Seen, gateways: bool, page: int) -> screens.Parts:
    f, p, kind = s.filter, s.port, _kind(s)
    rows = [(words.PORT, _port(s)), (words.TUNNEL, words.admins(None if s.table is None else len(s.table.admins))),
            (words.FILTER, kb.switch(SEC, ENABLED, f.enabled)),
            (words.LETS, words.lets(f.enabled, bool(f.allow), s.resolved.open_to_all))]
    chunk, cur, total = paging.cut(list(enumerate(f.allow)), page, PER, PER)
    lost = set(s.resolved.unresolved)
    listed = [(words.entry(e), words.entry_verb(fwkb.remove(n, e), e in lost)) for n, e in chunk]
    first = int(p.listening[0]) if p.listening else None
    tail = "".join([words.sshd(p.sshd, first, int(p.table), drift=p.drift, on=f.enabled, owner=kind),
                    words.owner(kind, str(s.owner.files[0]) if s.owner and s.owner.files else "",
                                str(s.owner.detail) if s.owner else ""),
                    words.rivals(s.rivals.ufw, s.rivals.firewalld),
                    words.listing(listed, fwkb.under(ALLOW, cur, total))])
    return terms.page(kb.path(), terms.SSH, rows, words.NOTE, tail=tail), common.under(gateways)


# ── фильтр ───────────────────────────────────────────────────────────────────
def _changing(e: RemoteError) -> bool:
    """Идёт смена порта: фильтр и список ждут её конца."""
    return e.name == "busy" and e.data.get("why") == "job" and e.data.get("kind") == KIND


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, (list, tuple)) and value else value


async def _put_filter(link: Link, on: bool) -> str | None:
    if on:
        await _fw(link).enable()
        return None
    return None if (await _fw(link).disable()).applied else words.OFF_LATER


def _filter_refused(e: RemoteError) -> str | None:
    why = e.data.get("why")
    if _changing(e):
        return words.BUSY
    if e.name == "unavailable" and why == SSHD:
        return words.SSHD_BLIND
    if e.name != "failed":
        return None
    if why == PORT_DRIFT:
        return words.drift_refused(_first(e.data.get("listening")), e.data.get("table"))
    return words.NO_ADDRESS if why == NO_ADDRESS else None


# ── список ───────────────────────────────────────────────────────────────────
def _entries(text: str) -> list[str]:
    """Записи через пробелы, запятые и переводы строк, без повторов."""
    got = list(dict.fromkeys(text.replace(",", " ").split()))
    if not got:
        raise section.Bad(terms.EMPTY)
    if len(got) > MOST:
        raise section.Bad(words.too_many(MOST))
    if any(len(e) > LONGEST for e in got):
        raise section.Bad(terms.too_long(words.ENTRY_WHAT, LONGEST))
    return got


async def _put_entries(link: Link, entries: list[str]) -> section.Marks:
    """Таблица по новому списку не встала — так и сказано: вход с нового адреса ещё закрыт. Подсвечены названные записи, что стоят в списке, — и уже бывшие в нём: добавить их ещё раз не ошибка."""
    added = await _fw(link).allow_add(entries)
    if not added.applied:
        raise section.Shut(words.ADDED_LATER)
    now = set(added.entries)
    return tuple(words.entry(e) for e in entries if e in now) or None


def _entry_refused(e: RemoteError) -> str | None:
    if e.name != "failed" or e.data.get("why") != ENTRY:
        return None
    entry = str(e.data.get("entry") or "")
    return words.ipv6(entry) if e.data.get("shape") == "ipv6" else words.not_entry(entry)


# ── порт ─────────────────────────────────────────────────────────────────────
def _port_number(text: str) -> int:
    lo, hi = SSH_PORT.limits.lo or 1, SSH_PORT.limits.hi or 65535
    got = parse_uint(text, lo, hi)
    if got is None:
        raise section.Bad(terms.bad_number(words.PORT_WHAT, lo, hi, ""))
    return got


async def _put_port(link: Link, port: int) -> section.Marks:
    """Смена принята — итог придёт событием. Отказ до приёма: тот же или занятый порт — ввод жив; конфигом владеет другая
    программа — вводить нечего."""
    try:
        await _ssh(link).port_change(Port(port))
    except RemoteError as e:
        why, d = e.data.get("why"), e.data
        if e.name == "failed" and why == FOREIGN_OWNER:
            raise section.Shut(words.FOREIGN) from None
        if e.name == "failed" and why == SAME:
            raise section.Bad(words.same(d.get("port") or port)) from None
        if e.name == "failed" and why == PORT_TAKEN:
            raise section.Bad(words.taken(d.get("port") or port, str(d.get("by") or ""))) from None
        if _changing(e):
            raise section.Bad(words.BUSY) from None
        raise
    return None


def _ask_port(s: Seen) -> section.Blocks:
    return terms.ask(words.PORT_ASK, terms.code(s.port.table), words.PORT_HINT)


section.declare(section.Section(
    SEC, kb.kind(SEC), _seen, _parts, page=SEC,
    toggles=(section.Toggle(ENABLED, words.FILTER, words.FILTER_SAID, put=_put_filter, refused=_filter_refused),),
    fields=(section.Field(ALLOW, "", lambda _s: words.ADD_ASK, _entries, _put_entries, _entry_refused),
            section.Field(SSH_PORT, words.PORT, _ask_port, _port_number, _put_port))))


# ── «убрать» ─────────────────────────────────────────────────────────────────
async def on_do(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Своё действие раздела — только «убрать»; прочие (таймер отката, финишеры порта прежних выпусков) устарели."""
    if callback_data.key != fwkb.DEL:
        await errors.tell(cb, Toast.stale)
        return
    target = (kb.kind(SEC), 0)
    allow = (await _fw(link).filter()).allow
    n, tag = fwkb.removing(callback_data.val)
    if not 0 <= n < len(allow) or entry_tag(allow[n]) != tag:
        await outcome.done_here(cb, db, target, data, fail=Toast.list_changed, state=state, link=link)
        return
    gone = str(allow[n])
    try:
        removed = await _fw(link).allow_remove([gone])
    except RemoteError as e:
        if errors.why(e) == ABSENT:
            await outcome.done_here(cb, db, target, data, fail=Toast.list_changed, state=state, link=link)
            return
        said = words.LAST_ADDRESS if errors.why(e) == LAST_ADDRESS else words.BUSY if _changing(e) else None
        if said is None:
            raise
        await errors.tell(cb, said)
        return
    await state.clear()
    toast = words.removed(gone) if removed.applied else words.removed_later(gone)
    await outcome.done_here(cb, db, target, data, toast=toast, trace=terms.plain(toast), state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.settings.fw")
    router.callback_query(SetCB.filter((F.sec == SEC) & (F.act == "do")))(on_do)
    return router


__all__ = ["make_router"]
