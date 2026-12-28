"""card.py — карточка шлюза (вид `gw` реестра: на него ведут и ссылки `gw-N` из сообщений и главной): линк и роль на
пути, пинг значением-кнопкой, нагрузка и здоровье со слов агента самого шлюза, трафик месяца, VPN за шлюзом, сеть и диск.

Сервер отвечает пачкой; агент шлюза — своей пачкой мгновенных чтений и долгим чтением проверок рядом. Все три идут разом:
молчащий шлюз держит экран не дольше одного предела, а не их суммы. Нет связи — «Нагрузка» и «Здоровье» говорят об этом,
строк питания и дисков нет, остальное — со слов сервера; момент замера тогда не выдумывается. Шлюз чужой линии
выпусков, на версии старше сервера, с ушедшими часами или не на связи с названной
сервером причиной — сказано под путём; чужой линии действий шлюзу («Сделать активным», «Восстановить») нет.

Пинг — сам значение: нажатие меряет заново, карточка на месте с подсвеченным новым значением; «нет ответа» — исход
замера, а не отказ. Второе нажатие, пока первое меряет, уходит без замера: замер — несколько секунд службы хоста.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.health import api as health_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from awgbot.bot import dialog, errors, outcome, reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.fleet import hosts
from awgbot.bot.handlers.admin.gateways import common
from awgbot.bot.keyboards.gateways import card as kb
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.middleware import ADMIN, arrows_of
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.gateways import card as words
from awgbot.render.gateways import terms



@dataclass(frozen=True)
class Pinged:
    """Исход замера пинга, который карточка показывает вместо запомненного: мс, `None` — не отвечает."""
    ms: int | None


def _gw(got: Any, n: int) -> tuple[bool, list[Any]]:
    """Ответы агента шлюза по местам (`got` — их список или отказ всех `n` разом): не узнать — `None`; первое — дошло
    ли хоть одно чтение."""
    items = [got] * n if isinstance(got, RemoteError) else list(got)
    return any(not isinstance(one, RemoteError) for one in items), [common.far(one) for one in items]


async def _read(link: Link, slot: int) -> tuple[list[Any], Any, Any, Any]:
    """Пачка сервера, пачка шлюза, проверки шлюза, документ настроек слота — разом; пачка сервера — как есть, без
    отказов. Документ и канал слота (часы шлюза) — рядом с пачкой: сервер собирает их чтением службы хоста."""
    slots = link.of(slots_api.Api, "slots")
    mon = link.of(mon_api.Api, "gw.mon", to=slot)
    updates = link.of(updates_api.Api, "updates")
    server, own, checks, slow = await asyncio.gather(
        link.batch(slots.get.call(slot), link.of(routing_api.Api, "routing").active.call(), slots.link.call(slot),
                   slots.lan.call(slot), slots.smb.call(slot), link.of(traffic_api.Api, "traffic").of_gateways.call(),
                   updates.gateway.call(slot), updates.installed.call()),
        reads.tried(link.batch(link.of(health_api.Api, "health", to=slot).resources.call(), mon.hardware.call(), to=slot),
                    common.SLOW_READ),
        reads.tried(mon.state(), common.SLOW_READ), reads.tried(link.batch(slots.cfg.call(slot), slots.channel.call(slot)), common.SLOW_READ))
    return reads.batch_ok(server, NO_SLOT), own, checks, slow


def _unbuilt(cfg: Any) -> str:
    """Почему сервер не собрал настройки шлюзу; собрал или не узнать — пусто: карточка без этого полна."""
    if isinstance(cfg, RemoteError):
        errors.note(cfg, errors.kind_of(cfg))
        return ""
    return next((str(e) for e in (cfg.env_err, cfg.link_err, cfg.uplink_err) if e), "")


async def parts(link: Link, clock: Clock, slot: int, *, arrows: bool, pinged: Pinged | None = None) -> screens.Parts:
    """(текст, панель) карточки; слота нет — отказ «слота нет» наружу. `pinged` — замер, только что сделанный."""
    (s, active, ln, lan, smb, usage, agent, installed), own, checks, slow = await _read(link, slot)
    cfg, channel = [slow] * 2 if isinstance(slow, RemoteError) else slow
    heard, (res, hw) = _gw(own, 2)
    told, (health,) = _gw([checks], 1)
    smart_failed = hw is not None and hw.smart == "fail"
    state = words.health(None if health is None or not health.checks else int(health.problems), smart_failed)
    carries = None if not s.usable else active.slot is not None and int(active.slot) == slot
    pinged_label = words.ping(pinged.ms, pinged.ms is None) if pinged is not None else words.ping(
        None if ln.ping is None else int(ln.ping.ms), bool(ln.ping_failed))
    rows = [(words.LINK, words.link(str(ln.iface), int(ln.port),
                                    None if ln.handshake_at is None else clock.elapsed(ln.handshake_at))),
            *([(words.KEYS, words.keys_wait(clock.tg_dt(ln.rekey.since), kb.recall(slot)))]
              if ln.rekey.stage == "staged" and ln.rekey.since is not None else []),
            (words.PING, kb.ping(pinged_label, slot)),
            (words.LOAD, words.load(None if res is None or res.cpu is None else int(res.cpu.shown),
                                    None if hw is None else hw.temp_mc, _ram(res)) if heard else terms.NO_LINK)]
    if hw is not None and hw.power is not None and hw.power.now:
        rows.append((words.POWER, words.power([str(c) for c in hw.power.now])))
    mine = next((u for u in usage if int(u.device) == int(s.device)), None)
    rows += [(words.traffic_label(clock), words.traffic(
                 None if mine is None else int(mine.month.rx) + int(mine.month.tx),
                 None if mine is None else reads.updown(mine.month, arrows))),
             (terms.HEALTH, kb.health(state if told or hw is not None else terms.NO_LINK, slot)),
             (terms.VPN, words.switch(bool(s.lan_mode), kb.vpn(slot)))]
    if s.lan_mode:
        rows.append((terms.ROUTER, kb.router(slot)))
    rows.append((terms.SETUP, kb.setup(slot)))
    twins = [(str(t.real), str(t.twin)) for t in lan.twins]
    blocks = [words.unseen(kb.nets(words.UNSEEN, slot)) if lan.space.issues else "",
              words.network(twins, None if ln.ext_ip is None else str(ln.ext_ip),
                            None if res is None else [(int(d.used), int(d.total)) for d in res.disks],
                            (int(smb.own), int(smb.peer)), kb.nets(words.ALL, slot)),
              kb.actions(slot, activate=carries is False and not s.replacing,
                         repair=bool(s.usable) and not s.replacing and state in (words.HEALTH_BAD, words.HEALTH_SMART)),
              words.foot(clock, None if res is None else res.at, kb.refresh(slot))]
    top = words.head(gw.path(), terms.name(slot, str(s.name), str(s.label)), ln.ok, carries, bool(s.replacing))
    why = _unbuilt(cfg) if s.usable else ""
    notes = [words.unbuilt(why)] if why else [] if s.usable else [words.other_line()]
    if s.usable and agent is not None and hosts.behind(str(agent.version), str(installed.version)):
        notes.append(words.behind(str(agent.version), str(installed.version)))
    if not isinstance(channel, RemoteError):
        if channel.clock_skew is not None:
            notes.append(words.clock_off(int(channel.clock_skew)))
        if not channel.online and channel.fault is not None:
            notes.append(words.fault(str(channel.fault.code), clock.tg_r(channel.fault.at)))
    return words.page(top, notes, rows, *blocks), common.under()


def _ram(res: Any) -> tuple[int, int] | None:
    """Память (занято, всего); чего-то не узнать — `None`."""
    if res is None or res.ram_total is None or res.ram_available is None:
        return None
    return int(res.ram_total) - int(res.ram_available), int(res.ram_total)


async def _screen(ref: int, **ctx: Any) -> screens.Parts | None:
    """Вид `gw`: шлюза нет (сняли, чужой номер ссылки) — экрана нет."""
    try:
        return await parts(ctx["link"], ctx["clock"], ref, arrows=arrows_of(ctx))
    except RemoteError as e:
        if common.gone(e):
            return None
        raise


screens.register(gw.CARD_KIND, _screen, role=ADMIN)


async def on_card(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  arrows: bool = False, **data: Any) -> None:
    """Карточка на месте нажатого: из списка, с соседнего экрана, «🔄» самой карточки."""
    slot = callback_data.slot
    await common.opened(cb, db, state, dict(data, link=link, clock=clock, arrows=arrows),
                        lambda: parts(link, clock, slot, arrows=arrows))


async def on_ping(cb: CallbackQuery, callback_data: GwSlotCB, state: FSMContext, db: Db, link: Link, clock: Clock,
                  arrows: bool = False, **data: Any) -> None:
    """Замер пинга сейчас; карточка — на месте нажатого, новое значение подсвечено."""
    slot, ctx = callback_data.slot, dict(data, link=link, clock=clock, arrows=arrows)
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            try:
                ms = await link.of(slots_api.Api, "slots").ping(slot)
            except RemoteError as e:
                await common.lost(cb, db, e, state, ctx)
                return
            await state.clear()            # нажатое под слоем ввода ввод закрывает
            got = Pinged(None if ms is None else int(ms))
            await outcome.done_here(cb, db, lambda: parts(link, clock, slot, arrows=arrows, pinged=got), ctx,
                                    mark=words.PING)
    except dialog.Taken:
        await cb.answer()                  # замер уже идёт: его итог покажет первое нажатие


def make_router() -> Router:
    router = Router(name="admin.gateways.card")
    router.callback_query(GwSlotCB.filter(F.action == gw.CARD))(on_card)
    router.callback_query(GwSlotCB.filter(F.action == kb.PING))(on_ping)
    return router


__all__ = ["Pinged", "make_router", "parts"]
