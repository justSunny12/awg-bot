"""access.py — «🛡 SSH-доступ» шлюза: порт sshd, откуда вход открыт всегда, фильтр снаружи и список адресов, которым он
открыт. Подсети, которым вход открыт мимо фильтра, не вставшие в строку, — дверью в «🛡 SSH изнутри» (`inside.py`).

Читает и пишет агент шлюза (`to=слот`): `firewall`, `sshaccess`, `gw.sshaccess.always`, `gw.host.plumbing`. Разбор
введённого, запись фильтра, списка и порта и их отказы — общие с SSH-доступом сервера (`bot/inbound.py`); здесь — то, чем
шлюз отличается: локальная сеть, сервер AWG и подсети других шлюзов открыты всегда, фильтра нет, пока обвязка старого
образца, конфиг sshd часто ведёт OMV — тогда у порта нет глагола. Чужой конфиг бот не трогает и не предлагает.

Канал шлюз—сервер идёт по линку, а не этим входом: смена порта и фильтра его не рвёт, ответ приходит. Ответа нет —
исход неизвестен, и так сказано. До шлюза не достучались — раздел открывается строкой «нет связи», без тумблеров и
списка; шлюз другой линии выпусков — строкой, что его сначала обновить: действий ему не предлагаем.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import Filter, Resolved, Rivals
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.sshaccess import api as gw_api
from awgbot.agent.gw.sshaccess.model import Always
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.sshaccess.model import PortFact, SshdOwner
from awgbot.bot import errors, inbound, outcome, paging, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.gateways import entry
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import access as akb
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.settings import section
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.gateways import access as words
from awgbot.render.gateways import terms as gw
from awgbot.render.settings import fw as same
from awgbot.render.settings.terms import plain
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast
from awgbot.render.textfmt.fit import Step

PER: Final = 5                           # строк списка: над ним таблица, предупреждения и пояснение
NETS: Final = 3                          # подсетей в строке; больше — первая и дверь в список
WANTED: Final = {kb.ON: True, kb.OFF: False}
OLD: Final = frozenset({"old", "none"})  # обвязка без цепочки входа: фильтра нет, включать нечем


@dataclass(frozen=True)
class Seen:
    """`filter` … `rivals` — одной пачкой шлюзу: `None` — до шлюза не достучались; `always`, `owner` — со службой хоста
    шлюза: `None` — не узнать."""
    slot: Slot
    filter: Filter | None = None
    port: PortFact | None = None
    resolved: Resolved | None = None
    rivals: Rivals | None = None
    always: Always | None = None
    owner: SshdOwner | None = None


def _fw(link: Link, slot: int) -> Any:
    return link.of(firewall_api.Inbound, "firewall", to=slot)


def _ssh(link: Link, slot: int) -> Any:
    return link.of(sshaccess_api.Api, "sshaccess", to=slot)


def _always(link: Link, slot: int) -> Any:
    return reads.tried(link.of(gw_api.Api, "gw.sshaccess", to=slot).always(), limit=common.SLOW_READ)


async def _batch(link: Link, slot: int, *calls: Any) -> list[Any] | None:
    """Пачка шлюзу; до него не достучались — `None`, шлюза нет и прочие отказы — наружу."""
    try:
        got = await link.batch(*calls, to=slot)
    except RemoteError as e:
        common.far(e)
        return None
    failed = next((one for one in got if isinstance(one, RemoteError)), None)
    if failed is not None:
        common.far(failed)
        return None
    return got


async def _seen(link: Link, slot: int) -> Seen:
    fw, ssh = _fw(link, slot), _ssh(link, slot)
    row, got, always, owner = await asyncio.gather(
        link.of(slots_api.Api, "slots").get(slot),
        _batch(link, slot, fw.filter.call(), ssh.port.call(), fw.resolved.call(), fw.rivals.call()),
        _always(link, slot), reads.tried(ssh.owner(), limit=common.SLOW_READ))
    if got is None:
        return Seen(row)
    filter_, port, resolved, rivals = got
    return Seen(row, filter_, port, resolved, rivals, common.far(always), common.far(owner))


def _head(s: Seen) -> str:
    return rich.path(*kb.path_of(int(s.slot.id), gw.name(int(s.slot.id), s.slot.name, s.slot.label)), Step(gw.step(gw.SSH)))


def _nets(slot: int, nets: tuple[str, ...]) -> tuple[list[str], str]:
    if len(nets) <= NETS:
        return list(nets), ""
    return [nets[0]], akb.inside(slot, words.rest(len(nets) - 1))


def _port(slot: int, p: PortFact, kind: str | None) -> str:
    """Глагол — только когда конфиг sshd ведёт бот, это известно и sshd запущен: иначе смену агент отвергнет."""
    if p.change is not None:
        return same.changing(int(p.change.before), int(p.change.after))
    if p.sshd == "stopped":
        return words.port_down(int(p.table))
    if kind == "none":
        return f"{p.table} · {akb.port(slot)}"
    return words.port_owned(int(p.table), kind) if kind in words.OWNED else str(p.table)


def _warnings(s: Seen, f: Filter, p: PortFact, kind: str | None) -> list[str]:
    """Каждое предупреждение — по своему полю; несколько сразу — все."""
    o, a, table = s.owner, s.always, int(p.table)
    out = [same.owner(kind, str(o.files[0]) if o and o.files else "", str(o.detail) if o else "")]
    if p.sshd != "stopped":
        out.append(same.sshd(p.sshd, int(p.listening[0]) if p.listening else None, table, drift=p.drift, on=f.enabled,
                             owner=kind))
    if o is not None and o.kind == "omv" and o.port is not None and int(o.port) != table:
        out.append(words.omv_port(int(o.port), table))
    if p.sshd == "listening" and o is not None and o.effective and table not in {int(x) for x in o.effective}:
        out.append(words.conf_port(int(o.effective[0]), table))
    others = [int(x) for x in p.listening if int(x) != table]
    if others and not p.drift:
        out.append(words.extra(others, table))
    if a is not None and a.omv_rules:
        out.append(words.omv_rules(int(a.omv_rules)))
    if s.rivals is not None:
        out.append(same.rivals(s.rivals.ufw, s.rivals.firewalld))
    return out


def _parts(s: Seen, page: int) -> screens.Parts:
    slot, f, p, a = int(s.slot.id), s.filter, s.port, s.always
    if not s.slot.usable or f is None or p is None or s.resolved is None:
        return _head(s) + rich.para(words.OFFLINE if s.slot.usable else gw.OTHER_LINE), common.under()
    kind = None if s.owner is None else str(s.owner.kind)
    plumbing = None if a is None else str(a.plumbing)
    outside = words.lets(plumbing, f.enabled, bool(f.allow))
    rows = [(words.PORT, _port(slot, p, kind)),
            (words.TUNNEL, words.tunnel(None if a is None else len(a.admin_ips) + len(a.admin_extra))),
            (words.LAN, words.nets(*_nets(slot, () if a is None else tuple(map(str, a.lan))))),
            (words.PEERS, words.NETS_UNKNOWN if a is None else words.peers(*_nets(slot, tuple(map(str, a.peer_nets))))),
            (words.OUTSIDE, outside if plumbing in OLD else f"{outside} · {akb.switch(slot, f.enabled)}")]
    chunk, cur, total = paging.cut(list(enumerate(f.allow)), page, PER, PER)
    lost = set(s.resolved.unresolved)
    listed = [(same.entry(e), same.entry_verb(akb.remove(slot, n, e), e in lost)) for n, e in chunk]
    return "".join([_head(s), rich.facts(rows), *_warnings(s, f, p, kind), rich.facts(listed) if listed else "",
                    akb.under(slot, cur, total), rich.quote(words.NOTE, more=True)]), common.under()


async def _screen(slot: int, *, link: Link, place: Place | None = None, **_: Any) -> screens.Parts:
    return _parts(await _seen(link, slot), paging.page_of(place, kb.SSH_KIND, slot))


screens.register(kb.SSH_KIND, _screen, role=ADMIN)


# ── порт ─────────────────────────────────────────────────────────────────────
async def _port_seen(link: Link, slot: int) -> tuple[PortFact, Any]:
    port, plumbing = await link.batch(_ssh(link, slot).port.call(),
                                      link.of(host_api.Api, "gw.host", to=slot).plumbing.call(), to=slot)
    if isinstance(port, RemoteError):
        raise port
    return port, common.far(plumbing)


def _ask_port(seen: tuple[PortFact, Any]) -> section.Blocks:
    port, plumbing = seen
    lan = None if plumbing is None or plumbing.lan_addr is None else str(plumbing.lan_addr)
    return words.ask_port(int(port.table), lan)


async def _put_port(link: Link, slot: int, port: int) -> section.Marks:
    await inbound.put_port(_ssh(link, slot), port)
    return None


# ── список ───────────────────────────────────────────────────────────────────
async def _nothing(_link: Link, _slot: int) -> None:
    return None


def _marks(got: inbound.Taken) -> section.Marks:
    """Стоящее само подсвечено (и бывшее в списке: добавить ещё раз не ошибка), вошедшее в сеть списка — названо с этой
    сетью; ничего нового — так и сказано."""
    marks = tuple(same.entry(e) for e in got.seen) or None
    if got.covered:
        rows = [words.covered(e, net) for e, net in got.covered]
        raise section.Partly(gw.NOT_ADDED, rows, title=words.NOT_ADDED_TITLE, marks=marks)
    if not got.fresh:
        raise section.Bad(words.ALL_THERE)
    return marks


async def _put_entries(link: Link, slot: int, got: list[str]) -> section.Marks:
    fw = _fw(link, slot)
    before = [str(e) for e in (await fw.filter()).allow]
    return _marks(inbound.taken(got, before, [str(e) for e in (await inbound.add(fw, got)).entries]))


entry.declare(entry.Entry(kb.IN_PORT, kb.SSH_KIND, kb.SSH, words.PORT, _port_seen, _ask_port, inbound.port_number,
                          _put_port))
entry.declare(entry.Entry(kb.IN_ADDRESS, kb.SSH_KIND, kb.SSH, "", _nothing, lambda _s: words.ADD_ASK, inbound.entries,
                          _put_entries, inbound.entry_refused))


# ── нажатия ──────────────────────────────────────────────────────────────────
async def on_open(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    slot, place = callback_data.slot, show.origin(cb)[1]
    await common.opened(cb, db, state, dict(data, link=link), lambda: _screen(slot, link=link, place=place))


async def on_filter(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Тумблер пишет положение, которое несёт кнопка: второе касание — та же запись, а не обратная."""
    slot, on = callback_data.slot, WANTED.get(callback_data.val)
    if on is None:
        await errors.tell(cb, Toast.stale)
        return
    try:
        said = await inbound.put_filter(_fw(link, slot), on)
    except RemoteError as e:
        refused = None if common.gone(e) else inbound.filter_refused(e)
        if refused is None:
            await common.lost(cb, db, e, state, dict(data, link=link))
            return
        await errors.tell(cb, refused)
        return
    await state.clear()
    toast = said or (words.TURNED_ON if on else words.TURNED_OFF)
    await outcome.done_here(cb, db, (kb.SSH_KIND, slot), data, toast=toast, alert=bool(said), mark=words.OUTSIDE,
                            trace=toast, state=state, link=link)


async def on_del(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    target = (kb.SSH_KIND, callback_data.slot)
    try:
        gone = await inbound.remove(_fw(link, callback_data.slot), callback_data.val)
    except inbound.Refused as e:
        await errors.tell(cb, str(e))
        return
    except RemoteError as e:
        await common.lost(cb, db, e, state, dict(data, link=link))
        return
    if gone is None:
        await outcome.done_here(cb, db, target, data, fail=Toast.list_changed, state=state, link=link)
        return
    await state.clear()
    toast = same.removed(gone.entry) if gone.applied else same.removed_later(gone.entry)
    await outcome.done_here(cb, db, target, data, toast=toast, trace=plain(toast), state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.gateways.access")
    for action, handler in ((kb.SSH, on_open), (akb.FILTER, on_filter), (akb.DEL, on_del)):
        router.callback_query(GwSlotCB.filter(F.action == action))(handler)
    return router


__all__ = ["make_router"]
