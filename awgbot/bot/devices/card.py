"""card.py — карточка устройства у администратора как предмет: чтения одной пачкой, склейка экрана и устройство нажатой
кнопки. Она же — хозяин слоёв правки: слой берёт прочитанное для карточки под ним (`pressed`) и не читает второй раз.

Путь ведёт туда, откуда устройство видно: карточка профиля-владельца, «Мои устройства» или «Без владельца». Причины
закрытия администратору агент отдаёт все, скрытые от владельца тоже. Строка доступа через шлюзы — когда доступ включён и
владельцу разрешён или трафик через шлюзы в месяце был.

Устройство-шлюз, которого нет ни в одном слоте (двойник в окне переезда профилей: в слоте — его пара) — только факты: управлять им,
пока идёт переезд, нельзя, и кнопок действий у него нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from aiogram.types import CallbackQuery

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device, Parties
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Switch
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage, RfState
from awgbot.bot import reads, screens
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.devices import issue, read
from awgbot.bot.keyboards.bar import bar, steps
from awgbot.bot.keyboards.devices import card as kb
from awgbot.bot.middleware import ADMIN
from awgbot.proto.client import Call
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.devices import card as words
from awgbot.render.devices import mine as mine_words
from awgbot.render.devices import unassigned as unassigned_words
from awgbot.render.devices.terms import manual
from awgbot.render.textfmt.fit import Step

Place = Literal["profile", "mine", "nobody"]        # чьё: профиля, своё администратора, без владельца


@dataclass(frozen=True)
class Seen:
    """Устройство и всё, что о нём показывает карточка."""
    device: Device
    usage: DeviceUsage
    parties: Parties
    closure: Closure
    switch: Switch
    rf_state: RfState
    slots: list[Slot]
    whose: Place
    more: list[Any]                      # ответы чтений, которые добавил слой

    @property
    def id(self) -> int:
        return int(self.device.id)

    @property
    def name(self) -> str:
        return issue.title(self.device)

    @property
    def serves(self) -> bool:
        """Устройство само стоит в слоте шлюза. Двойник окна переезда — нет: слот его пары держит оригинал."""
        return any(int(s.device) == self.id for s in self.slots)


async def seen(link: Link, who: Who, n: int, *extra: Call) -> Seen:
    """Устройство `n` одной пачкой; его нет — отказ наружу."""
    devices = link.of(devices_api.Api, "devices")
    traffic = link.of(traffic_api.Api, "traffic")
    slots = link.of(slots_api.Api, "slots")
    got = reads.batch_ok(await link.batch(
        devices.get.call(n), traffic.of_device.call(n), devices.parties.call(n),
        link.of(blocks_api.Api, "blocks").device.call(n), link.of(routing_api.Api, "routing").device.call(n),
        traffic.rf_state.call(), slots.list.call(), *extra), NO_DEVICE)
    d: Device = got[0]
    whose: Place = "nobody" if d.foreign else "mine" if int(d.profile) == int(who.profile or 0) else "profile"
    return Seen(device=d, usage=got[1], parties=got[2], closure=got[3], switch=got[4], rf_state=got[5], slots=got[6],
                whose=whose, more=got[7:])


def above(s: Seen) -> tuple[Step, ...]:
    """Путь до карточки вместе с ней."""
    here = Step(s.name, kb.door(s.id).pack(), subject=True)
    if s.whose == "nobody":
        return *steps(ADMIN), Step(unassigned_words.NAME, Menu(action="unassigned").pack()), here
    if s.whose == "mine":
        return *steps(ADMIN), Step(mine_words.NAME, Menu(action="devices").pack()), here
    owner = s.parties.owner
    return *steps(ADMIN, "profiles"), Step(owner.name, ClientCB(action="open", client_id=int(owner.profile)).pack(), subject=True), here


def under(s: Seen, gateways: bool) -> Any:
    """Панель карточки и экранов под ней; `gateways` — «🛰» в ней (данные обновления)."""
    got = bar(ADMIN, "profiles" if s.whose == "profile" else "home", gateways=gateways, at_root=False)
    assert got is not None
    return got


def parts(clock: Clock, s: Seen, *, arrows: bool, gateways: bool) -> screens.Parts:
    """(текст, панель) карточки; `arrows` — трафик частями ↑ и ↓, `gateways` — «🛰» в панели (данные обновления)."""
    d, u, reasons = s.device, s.usage, frozenset(s.closure.reasons)
    rf = int(u.rf_month.rx) + int(u.rf_month.tx)
    f = words.AdminFacts(
        name=s.name, address=str(d.address), owned=s.whose != "nobody", online=bool(u.online), seen=u.last_handshake,
        used=int(u.month.rx) + int(u.month.tx), limit=int(u.limit), profile_limit=int(u.profile_limit),
        rf=rf if rf or (s.rf_state.enabled and s.switch.allowed) else None, reasons=reasons,
        holder=None if s.parties.holder is None else reads.person(s.parties.holder), handover=bool(d.handover),
        keyed=bool(d.keyed), split=reads.updown(u.month, arrows))
    if d.gateway and not s.serves:
        return words.twin(above(s), clock, f), under(s, gateways)
    return words.admin(above(s), clock, f, kb.admin(s.id, gen=bool(d.keyed), unblock=bool(manual(reasons))), tune=kb.tune(s.id)), under(s, gateways)


async def pressed(cb: CallbackQuery, link: Link, who: Who, n: int, *extra: Call) -> Seen | None:
    """Устройство нажатой кнопки (`extra` — чтения слоя той же пачкой); его нет — всплывашка и `None`."""
    try:
        return await seen(link, who, n, *extra)
    except RemoteError as e:
        await read.refused(cb, e, read.GONE)
        return None


__all__ = ["Place", "Seen", "above", "parts", "pressed", "seen", "under"]
