"""table.py — строки таблиц устройств богатого экрана: ряд устройства со значком по причинам, видимым смотрящему, и
значение справа — связь или чьё оно. Общие у «📱 Устройства» и выбора под выдачу."""
from __future__ import annotations

from collections.abc import Callable

from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.devices.model import Device, Held
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.bot import reads
from awgbot.bot.agent import Link
from awgbot.bot.devices import read
from awgbot.bot.keyboards import device_row
from awgbot.render import device_label
from awgbot.render.clock import Clock
from awgbot.render.devices import terms

Line = tuple[device_row.Row, str]       # ряд устройства и значение справа


def lines(devices: list[Device], usage: list[DeviceUsage], closures: list[DeviceClosure],
          right: Callable[[int], str]) -> list[Line]:
    return [(r, right(r.device)) for r in device_row.ordered(device_row.rows(devices, usage, closures, []))]


def seen(clock: Clock, usage: list[DeviceUsage]) -> Callable[[int], str]:
    """Связь устройства по его расходу; расхода нет (заведено между чтениями) — не подключалось."""
    of = {int(u.device): u for u in usage}

    def say(n: int) -> str:
        u = of.get(n)
        return device_label.seen(clock, online=u is not None and u.online, last=None if u is None else u.last_handshake)
    return say


async def held(link: Link, clock: Clock, holder: int, lent: list[Held], *, whose: bool) -> list[Line]:
    """Переданное смотрящему; `whose` — справа владелец, а не связь."""
    usage, closures = await read.held_state(link, holder, lent)
    names = {int(h.device.id): reads.person(h.owner).name for h in lent}
    return lines([h.device for h in lent], usage, closures,
                 (lambda n: terms.of(names[n])) if whose else seen(clock, usage))


__all__ = ["Line", "held", "lines", "seen"]
