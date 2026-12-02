"""panel.py — главная администратора: одна пачка чтений агента и склейка экрана; «🔄 Обновить» прежних сообщений
и ссылка «обновлено … 🔄» — замер сейчас и главная на месте.

Что в прежней версии было решением о предмете, бот не повторяет: кто «на связи» — по опорному моменту опроса,
только люди и пара переезда одним устройством (`traffic.online`; устройство без профиля — устройство, но не
профиль), кому подписка «истекает» — `subscription.expiring`, кто в переезде человек, а кто шлюз —
`migration.progress`, виден ли доступ через шлюзы и работает ли он — `routing.subject` профиля администратора,
кто несёт трафик и жив ли резерв — `routing.active` и `routing.slots` по замерам такта, показывать ли строку
трафика через шлюзы и почему учёт не идёт — `traffic.rf_shown`. Бот считает только показ: счётчики, порядок строк, ссылки. Уведомления по итогам замера идут
очередью агента — здесь их не шлют.
"""
from __future__ import annotations

from typing import Any, Final

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.access.model import Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, Progress
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active, SlotHealth, Standing, Subject
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Online, RfShown, Total
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Run, UpdatesState
from awgbot.bot import show
from awgbot.bot.agent import Link
from awgbot.bot.keyboards import admin as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.panel import admin as words


def _metrics(r: Resources | None) -> words.Metrics | None:
    if r is None:
        return None
    used = None if r.ram_total is None or r.ram_available is None else int(r.ram_total) - int(r.ram_available)
    return words.Metrics(cpu=None if r.cpu is None else float(r.cpu.shown), ram=None if r.ram is None else float(r.ram.shown),
                         ram_used=used, ram_total=None if r.ram_total is None else int(r.ram_total),
                         disks=[(int(d.used), int(d.total)) for d in r.disks])


def _rf(subject: Subject | None) -> words.Rf:
    """Доступ через шлюзы глазами администратора: «нет доступа» — строки и кнопки нет."""
    if subject is None or subject.state == "off":
        return ""
    return "up" if subject.state == "up" else "down"


# «недоступен» и «мёртв» по окну замеров человеку — одно: резерв не отвечает
_RESERVE: Final[dict[Standing, words.Reserve]] = {"alive": "alive", "unavailable": "silent", "dead": "silent",
                                                   "unknown": "checking"}


def _gateways(active: Active, health: list[SlotHealth], rows: list[Slot]) -> words.Gateways:
    """Несущий трафик и резервные слоты выбора (по порядку замеров) с именами из перечня слотов."""
    named = {int(s.id): words.Gw(slot=int(s.id), name=str(s.name), label=str(s.label)) for s in rows}

    def gw(slot: int) -> words.Gw:
        return named.get(slot) or words.Gw(slot=slot)

    carrying = None if active.slot is None else gw(int(active.slot))
    standby = [(gw(int(h.slot)), _RESERVE[h.standing]) for h in health
               if carrying is None or int(h.slot) != carrying.slot]
    return words.Gateways(active=carrying, standby=standby)


def _tail(upd: UpdatesState, run: Run | None, mig: MigrationState, progress: Progress) -> words.Tail:
    going = run if run is not None and run.state == "running" else None
    moving = (progress.profiles_done, progress.profiles_total, progress.devices_done, progress.devices_total,
              progress.gateways_done, progress.gateways_total) if mig.stage == "running" else None
    return words.Tail(available=str(upd.available or ""),
                      run=None if going is None else (str(going.tag), int(going.n), int(going.total)),
                      migration=moving)


async def render(*, who: Who, link: Link, clock: Clock, port: Any, **_: Any) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) главной администратора."""
    traffic = link.of(traffic_api.Api, "traffic")
    migration = link.of(migration_api.Api, "migration")
    updates = link.of(updates_api.Api, "updates")
    routing = link.of(routing_api.Api, "routing")
    calls = [link.of(peers_api.Service, "peers").alive.call(), link.of(health_api.Api, "health").resources.call(),
             traffic.online.call(), link.of(subscription_api.Api, "subscription").expiring.call(),
             link.of(devices_api.Api, "devices").unassigned_count.call(), traffic.month_total.call(),
             traffic.rf_shown.call(), updates.state.call(), updates.run.call(), migration.state.call(),
             migration.progress.call(), routing.active.call(), routing.slots.call(),
             link.of(slots_api.Api, "slots").list.call()]
    profile = who.profile
    if profile is not None:
        calls.append(routing.subject.call(profile))
    got = await link.batch(*calls)
    for one in got:
        if isinstance(one, RemoteError):
            raise one
    alive: Alive = got[0]
    res: Resources | None = got[1]
    online: list[Online] = got[2]
    total: Total = got[5]
    shown: RfShown = got[6]
    subject: Subject | None = got[14] if profile is not None else None
    # профилей — без устройств без профиля: у них `profile` — `None`
    people = len({o.profile for o in online if o.profile is not None})
    rf = _rf(subject)
    t = words.Traffic(month=int(total.month.rx) + int(total.month.tx),
                      rf=int(total.rf_server.rx) + int(total.rf_server.tx), rf_shown=shown.visible,
                      rf_fault=shown.fault is not None)
    text = words.main_text(clock, port.identity().username or "",
                           host=None if res is None else res.hostname,
                           alive=alive.ok,
                           uptime=None if res is None else res.uptime,
                           metrics=_metrics(res),
                           rf=rf,
                           online=(people, len(online)),
                           expiring=len(got[3]),
                           unassigned=int(got[4]),
                           traffic=t,
                           tail=_tail(got[7], got[8], got[9], got[10]),
                           at=None if res is None else res.at,
                           gateways=_gateways(got[11], got[12], got[13]))
    return text, kb.admin_main(rf_visible=bool(rf), profile=int(profile or 0))


async def refresh(link: Link) -> None:
    """Замер сейчас: ресурсы хоста и живость AWG (прежде — по последнему такту)."""
    await link.of(health_api.Api, "health").measure()
    await link.of(peers_api.Service, "peers").alive_refresh()


async def on_refresh(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """«🔄 Обновить» прежних сообщений: всплывашка сразу, замер, главная на месте сообщения под кнопкой."""
    await cb.answer(words.REFRESHING)
    await refresh(data["link"])
    _, chat, _ = show.origin(cb)
    data.pop("bot", None)
    data.pop("chat_id", None)
    await show.edit_nav(cb, db, *await render(chat_id=chat, state=state, db=db, **data))


__all__ = ["on_refresh", "refresh", "render"]
