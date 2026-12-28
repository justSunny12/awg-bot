"""fw.py — «🛡 SSH-доступ»: порт входа, фильтр снаружи и список адресов, которым он открыт.

Фильтр, список и порт названы ключами настроек, а пишут их свои операции агента (`firewall.enable`/`disable`,
`allow_add`/`allow_remove`, `sshaccess.port_change`): правила безопасности — у них. Бот ничего не «чинит» за агента и не
повторяет действие сам: отказ сказан словами или уходит входу. Порт меняет задание службы хоста: принято — в строке порта
«меняю», итог приходит событием. Разбор введённого, запись и отказы — общие с SSH-доступом шлюза (`bot/inbound.py`).

Служба хоста молчит — экран открывается: порт таблицы и список адресов известны всегда, фильтр выключить и адрес добавить
можно и тогда. Чего не узнать, сказано словами, а не умолчанием: сколько устройств администратора, кто ведёт sshd_config
(тогда порта отсюда не сменить), какой порт слушает sshd.

«убрать» несёт номер адреса и его метку: список с показа сдвинулся — ничего не убираем наугад. Прочие действия
раздела прежних выпусков (таймер отката, финишеры порта) устарели: срока отката нет.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import ALLOW, ENABLED, SSH_PORT, Filter, HostTable, Resolved, Rivals
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.sshaccess.model import PortFact, SshdOwner
from awgbot.bot import errors, inbound, outcome, paging, reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import fw as fwkb
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section
from awgbot.bot.store import Db
from awgbot.render.settings import fw as words
from awgbot.render.settings import terms
from awgbot.render.textfmt.atoms import Toast

SEC: Final = kb.SSH
# строк списка на экране: выше раздел перестаёт помещаться в экран телефона — над списком таблица и пояснение
PER: Final = 5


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
    return terms.page(kb.path(), terms.SSH, rows, tail=tail), common.under(gateways)


async def _put_filter(link: Link, on: bool) -> str | None:
    return await inbound.put_filter(_fw(link), on)


async def _put_entries(link: Link, _ref: int, entries: list[str]) -> section.Marks:
    """Подсвечены названные записи, что стоят в списке, — и уже бывшие в нём: добавить их ещё раз не ошибка."""
    now = set((await inbound.add(_fw(link), entries)).entries)
    return tuple(words.entry(e) for e in entries if e in now) or None


async def _put_port(link: Link, _ref: int, port: int) -> section.Marks:
    """Смена принята — итог придёт событием."""
    await inbound.put_port(_ssh(link), port)
    return None


def _ask_port(s: Seen) -> section.Blocks:
    return terms.ask(words.PORT_ASK, terms.code(s.port.table), words.PORT_HINT)


section.declare(section.Section(
    SEC, kb.kind(SEC), _seen, _parts, page=SEC,
    toggles=(section.Toggle(ENABLED, words.FILTER, words.FILTER_SAID, put=_put_filter, refused=inbound.filter_refused),),
    fields=(section.Field(ALLOW, "", lambda _s: words.ADD_ASK, inbound.entries, _put_entries, inbound.entry_refused,
                          hide=words.ADD),
            section.Field(SSH_PORT, words.PORT, _ask_port, inbound.port_number, _put_port))))


# ── «убрать» ─────────────────────────────────────────────────────────────────
async def on_do(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Своё действие раздела — только «убрать»; прочие (таймер отката, финишеры порта прежних выпусков) устарели."""
    if callback_data.key != fwkb.DEL:
        await errors.tell(cb, Toast.stale)
        return
    target = (kb.kind(SEC), 0)
    try:
        gone = await inbound.remove(_fw(link), callback_data.val)
    except inbound.Refused as e:
        await errors.tell(cb, str(e))
        return
    if gone is None:
        await outcome.done_here(cb, db, target, data, fail=Toast.list_changed, state=state, link=link)
        return
    await state.clear()
    toast = words.removed(gone.entry) if gone.applied else words.removed_later(gone.entry)
    await outcome.done_here(cb, db, target, data, toast=toast, trace=terms.plain(toast), state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.settings.fw")
    router.callback_query(SetCB.filter((F.sec == SEC) & (F.act == "do")))(on_do)
    return router


__all__ = ["make_router"]
