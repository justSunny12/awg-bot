"""read.py — чтения устройства, общие у ролей.

Устройство по номеру читается двумя способами: `device` — отказ наружу, его ловит обработчик своей таблицей;
`device_of` — `None`, для вида реестра и развилки «нет — другой экран». Таблица «устройства нет» одна на всех (`GONE`):
таблица модуля — только она и свои коды поверх, иначе одно и то же пропавшее устройство на одном экране говорит одно,
на соседнем — другое. «Нет» — и отказ владения: не-администратору агент не говорит, пропало устройство или уже не его,
а человеку это одно и то же (`gone`, `refused`).

Под выдачу (`stock`) — устройства профиля без стоящих в слотах шлюзов (их конфиг едет только в конфигурации шлюза) и
без переданных другу (настройки им берёт держатель) и переданные человеку. Ряды выбора (`rows`) — свои, следом переданные; значок — по причинам закрытия, видимым владельцу
(`DeviceClosure.shown`): выбор — экран выдачи, и тихая блокировка администратором значка на нём не даёт и ему самому.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Final, Mapping

from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device, Held
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import errors, reads
from awgbot.bot.agent import Link
from awgbot.bot.keyboards import device_row
from awgbot.proto.errors import RemoteError
from awgbot.render.textfmt.atoms import Toast

GONE: Final = {NO_DEVICE: Toast.no_device}         # устройства нет — нажатию всплывашка
OWNER: Final = "owner"                             # отказ `denied`: цель не своя или её нет


async def device(link: Link, n: int) -> Device:
    """Устройство по номеру; нет его или оно не своё — отказ наружу (`gone`)."""
    got: Device = await link.of(devices_api.Api, "devices").get(n)
    return got


async def device_of(link: Link, n: int) -> Device | None:
    """Устройство по номеру; нет его или оно не своё — `None`."""
    try:
        return await device(link, n)
    except RemoteError as e:
        if gone(e):
            return None
        raise


def gone(e: BaseException) -> bool:
    """Отказ значит «устройства у тебя нет»: пропало или уже не твоё."""
    return errors.why(e) == NO_DEVICE or (isinstance(e, RemoteError) and e.name == "denied"
                                          and e.data.get("why") == OWNER)


async def refused(event: CallbackQuery | Message, e: BaseException, words: Mapping[str, str] = GONE) -> str:
    """`errors.refused` операции над устройством: «не своё» говорится теми же словами, что «нет»."""
    if gone(e):
        return await errors.tell(event, GONE[NO_DEVICE])
    return await errors.refused(event, e, words)


@dataclass(frozen=True)
class Stock:
    """Устройства под выдачу: свои и переданные."""
    own: list[Device]
    held: list[Held]

    @property
    def devices(self) -> list[Device]:
        return [*self.own, *(h.device for h in self.held)]


async def stock(link: Link, who: Who, *, held: bool = True) -> Stock:
    """Что человек может получить: свои устройства без шлюзов и отданных другу и, с `held`, переданные ему. Чего у него по ответу входа
    нет, о том агент не спрашивается."""
    own = [] if who.profile is None else [d for d in await reads.devices_all(link, int(who.profile))
                                            if not d.gateway and d.holder is None]
    lent: list[Held] = []
    if held and who.held and who.holder is not None:
        lent = await link.of(devices_api.Api, "devices").held(int(who.holder))
    return Stock(own, lent)


def _shown(closures: list[DeviceClosure]) -> list[DeviceClosure]:
    return [dataclasses.replace(c, reasons=list(c.shown)) for c in closures]


async def own_state(link: Link, profile: int) -> tuple[list[DeviceUsage], list[DeviceClosure]]:
    """Расход и причины закрытия своих устройств — одной пачкой."""
    got = reads.batch_ok(await link.batch(
        link.of(traffic_api.Api, "traffic").of_devices.call(profile),
        link.of(blocks_api.Api, "blocks").devices.call(profile)), NO_PROFILE)
    return got[0], got[1]


async def held_state(link: Link, holder: int, held: list[Held]) -> tuple[list[DeviceUsage], list[DeviceClosure]]:
    """Расход и причины закрытия переданных. Списком причины отдаются только владельцу, поэтому держателю — по
    устройству, пачками не больше предела провода; устройство, снятое между чтениями, — без причин."""
    blocks = link.of(blocks_api.Api, "blocks")
    calls = [link.of(traffic_api.Api, "traffic").of_held.call(holder), *(blocks.device.call(int(h.device.id)) for h in held)]
    got = await reads.batched(link, calls)
    failed = next((one for one in got if isinstance(one, RemoteError) and not gone(one)), None)
    if failed is not None:
        raise failed
    usage = [] if isinstance(got[0], RemoteError) else got[0]
    return usage, [DeviceClosure(device=h.device.id, reasons=list(c.reasons), shown=list(c.shown))
                   for h, c in zip(held, got[1:]) if not isinstance(c, RemoteError)]


async def rows(link: Link, who: Who, found: Stock) -> list[device_row.Row]:
    """Ряды выбора под выдачу: свои, следом переданные. Держатель своего переданного на кнопке выбора не пишется —
    его не читаем."""
    out: list[device_row.Row] = []
    if found.own:
        usage, closures = await own_state(link, int(who.profile or 0))
        out += device_row.ordered(device_row.rows(found.own, usage, _shown(closures), []))
    if found.held:
        usage, closures = await held_state(link, int(who.holder or 0), found.held)
        out += device_row.ordered(device_row.rows([h.device for h in found.held], usage, _shown(closures), []))
    return out


__all__ = ["GONE", "OWNER", "Stock", "device", "device_of", "gone", "held_state", "own_state", "refused", "rows", "stock"]
