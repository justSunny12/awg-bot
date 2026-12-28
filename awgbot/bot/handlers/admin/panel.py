"""panel.py — главная администратора: пачка чтений агента и склейка экрана; «🔄 Обновить» прежних сообщений — замер
сейчас и главная на месте.

Решения о предмете бот не повторяет: кто «на связи» — по опорному моменту опроса, только люди и пара переезда одним
устройством (`traffic.online`; устройство без владельца — устройство, но не профиль), кому подписка «истекает» —
`subscription.expiring`, кто в переезде человек, а кто шлюз — `migration.progress`, виден ли доступ через шлюзы и
работает ли он — `routing.subject` профиля администратора, кто несёт трафик и жив ли резерв — `routing.active` и
`routing.slots` по замерам такта, включён ли доступ через шлюзы и почему учёт его трафика не идёт —
`traffic.rf_state`. Бот считает только показ: счётчики, порядок и число строк, двери. Уведомления по итогам замера идут
очередью агента — здесь их не шлют.

Имена и состояние истекающих — вторым заходом и только когда они есть: чаще всего их нет.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import ProfileClosure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, Progress
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, SlotHealth, Standing, Subject
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Link as SlotLink
from awgbot.agent.slots.model import Slot
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import Expiring
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Online, RfState, Total
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Run, UpdatesState
from awgbot.agent.users import api as users_api
from awgbot.bot import reads, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.devices import issue
from awgbot.bot.keyboards import admin as kb
from awgbot.bot.keyboards.bar import bar
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import terms as device_terms
from awgbot.render.panel import admin as words
from awgbot.render.profiles.roster import state_icon
from awgbot.render.textfmt import rich

ROWS: Final = 5                         # истекающих и своих устройств на виду; прочие — на своих экранах


def _metrics(r: Resources | None) -> words.Metrics | None:
    if r is None:
        return None
    used = None if r.ram_total is None or r.ram_available is None else int(r.ram_total) - int(r.ram_available)
    return words.Metrics(cpu=None if r.cpu is None else float(r.cpu.shown), ram=None if r.ram is None else float(r.ram.shown),
                         ram_used=used, ram_total=None if r.ram_total is None else int(r.ram_total),
                         disks=[(int(d.used), int(d.total)) for d in r.disks])


def _rf(subject: Subject | None) -> words.Rf:
    """Доступ через шлюзы глазами администратора: «нет доступа» — блока и кнопки нет."""
    return "" if subject is None or subject.state == "off" else subject.state


# «недоступен» и «мёртв» по окну замеров человеку — одно: резерв не отвечает
_RESERVE: Final[dict[Standing, words.Reserve]] = {"alive": "alive", "unavailable": "silent", "dead": "silent",
                                                   "unknown": "checking"}


def _gateways(active: Active, health: list[SlotHealth], rows: list[Slot], links: list[SlotLink]) -> words.Gateways:
    """Несущий трафик и резервные слоты выбора (по порядку замеров) с именами из перечня слотов и ответом линка."""
    named = {int(s.id): s for s in rows}
    pings = {int(ln.slot): int(ln.ping.ms) for ln in links if ln.ping is not None}
    bad = {int(h.slot): int(h.bad_for) for h in health}

    def gw(slot: int) -> words.Gw:
        s = named.get(slot)
        return words.Gw(slot=slot, name="" if s is None else str(s.name), label="" if s is None else str(s.label),
                        ping=pings.get(slot), bad_for=bad.get(slot, 0))

    carrying = None if active.slot is None else gw(int(active.slot))
    standby = [(gw(int(h.slot)), _RESERVE[h.standing]) for h in health
               if carrying is None or int(h.slot) != carrying.slot]
    return words.Gateways(active=carrying, standby=standby)


def _switch(rf: words.Rf, gateways: words.Gateways) -> str:
    """«переключить» на живой резерв — когда несущий лежит."""
    if rf != "down" or gateways.active is None:
        return ""
    return next((kb.switch(g.slot) for g, st in gateways.standby if st == "alive"), "")


def _tail(upd: UpdatesState, run: Run | None, mig: MigrationState, progress: Progress) -> words.Tail:
    going = run if run is not None and run.state == "running" else None
    moving = (progress.profiles_done, progress.profiles_total, progress.devices_done, progress.devices_total,
              progress.gateways_done, progress.gateways_total) if mig.stage == "running" else None
    return words.Tail(available=str(upd.available or ""),
                      run=None if going is None else (str(going.tag), int(going.n), int(going.total)),
                      migration=moving)


async def _soon(link: Link, clock: Clock, expiring: list[Expiring], online: set[int]) -> list[words.Soon]:
    """Первые истекающие по порядку агента; профиль, пропавший между чтениями, — без строки."""
    head = expiring[:ROWS]
    if not head:
        return []
    got = await link.batch(link.of(users_api.Api, "users").list.call("name", 0, reads.PAGE),
                           link.of(blocks_api.Api, "blocks").profiles.call())
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    found = await reads.profiles(link, {int(e.profile) for e in head}, got[0])
    closures: list[ProfileClosure] = got[1]
    closed = {int(c.profile): frozenset(c.reasons) for c in closures}
    out = []
    for e in head:
        n = int(e.profile)
        p = found.get(n)
        if p is not None:
            icon = state_icon(reasons=closed.get(n, frozenset()), expired=False, pending=p.state == "pending",
                              online=n in online)
            out.append(words.Soon(icon=icon, profile=n, name=p.name, end=e.end))
    return out


async def _adding(state: FSMContext | None) -> bool:
    """Поверх главной открыт ввод имени устройства: «➕ Устройство» на это время снята."""
    return state is not None and (await state.get_data()).get("ctx_hide") == device_terms.ADD


def _mine(devices: list[Device], rf_profile: int | None, adding: bool) -> str:
    """Свои устройства: на виду — первые, кому настройки выдаются (не шлюз, не отдано другу, ключ у сервера есть)."""
    seen = [d for d in devices if not d.gateway and d.holder is None and d.keyed][:ROWS]
    return words.mine_fold(len(devices), [(int(d.id), issue.title(d), kb.issue_words(int(d.id))) for d in seen],
                           kb.mine_row(more=len(seen) < len(devices), rf_profile=rf_profile), adding=adding)


async def render(*, who: Who, link: Link, clock: Clock, state: FSMContext | None = None, gateways: bool = False,
                 **_: Any) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) главной администратора; `gateways` — «🛰» в панели (данные обновления)."""
    traffic = link.of(traffic_api.Api, "traffic")
    migration = link.of(migration_api.Api, "migration")
    updates = link.of(updates_api.Api, "updates")
    routing = link.of(routing_api.Api, "routing")
    devices = link.of(devices_api.Api, "devices")
    slots = link.of(slots_api.Api, "slots")
    calls = [link.of(peers_api.Service, "peers").alive.call(), link.of(health_api.Api, "health").resources.call(),
             traffic.online.call(), link.of(subscription_api.Api, "subscription").expiring.call(),
             devices.unassigned_count.call(), traffic.month_total.call(),
             traffic.rf_state.call(), updates.state.call(), updates.run.call(), migration.state.call(),
             migration.progress.call(), routing.active.call(), routing.slots.call(), slots.list.call(),
             slots.links.call()]
    profile = who.profile
    if profile is not None:
        calls += [routing.subject.call(profile), devices.list.call(profile, 0, reads.PAGE)]
    got = await link.batch(*calls)
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    alive: Alive = got[0]
    res: Resources | None = got[1]
    online: list[Online] = got[2]
    expiring: list[Expiring] = got[3]
    total: Total = got[5]
    shown: RfState = got[6]
    slot_rows: list[Slot] = got[13]
    subject: Subject | None = got[15] if profile is not None else None
    # профилей — без устройств без владельца: у них `profile` — `None`
    people = {int(o.profile) for o in online if o.profile is not None}
    rf = _rf(subject)
    standing = _gateways(got[11], got[12], slot_rows, got[14])
    mine = "" if profile is None else _mine(await reads.devices_all(link, int(profile), got[16]),
                                            int(profile) if rf else None, await _adding(state))
    soon = await _soon(link, clock, expiring, people)
    t = words.Traffic(month=int(total.month.rx) + int(total.month.tx),
                      rf=int(total.rf_server.rx) + int(total.rf_server.tx), rf_on=shown.enabled,
                      rf_fault=shown.fault is not None)
    tail = _tail(got[7], got[8], got[9], got[10])
    text = "".join([
        words.host_head(None if res is None else res.hostname, alive.ok, None if res is None else res.uptime),
        words.metrics_para(_metrics(res)),
        words.rf_fold(rf, standing, _switch(rf, standing), kb.rf_row()),
        words.profiles_fold(clock, online=(len(people), len(online)), expiring=len(expiring), unassigned=int(got[4]),
                            soon=[(p, kb.extend(p.profile)) for p in soon], actions=kb.profiles_row()),
        mine,
        rich.facts([*words.traffic_facts(clock, t),
                    *words.tail_facts(tail, kb.update(tail.available) if tail.available else "")]),
        words.refreshed(clock, None if res is None else res.at)])
    under = bar(ADMIN, "home", gateways=gateways, at_root=True)
    assert under is not None
    return text, under


async def refresh(link: Link) -> None:
    """Замер сейчас: ресурсы хоста и живость AWG (прежде — по последнему такту)."""
    await link.of(health_api.Api, "health").measure()
    await link.of(peers_api.Service, "peers").alive_refresh()


async def on_refresh(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """«🔄 Обновить» прежних сообщений: всплывашка сразу, замер, главная на месте сообщения под кнопкой."""
    await cb.answer(words.REFRESHING)
    await refresh(data["link"])
    _, place, _ = show.origin(cb)
    await show.edit_nav(cb, db, *await render(**screens.context(data, place=place, state=state, db=db)))


__all__ = ["ROWS", "on_refresh", "refresh", "render"]
