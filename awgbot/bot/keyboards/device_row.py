"""Кнопки устройств в списках (карточка профиля, устройства профиля, свои устройства): ряды из ответов агента,
шлюзы — всегда вверху, подпись — от `render/device_label`, нажатие — карточка устройства.

Ряды собираются здесь один раз для всех списков: значок и подпись у одного и того же устройства не расходятся между
экранами. Держатель на кнопке — подпись его учётки Telegram, пока её нет — имя профиля."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.devices.model import Device, Lent
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.bot.callbacks import DeviceCB
from awgbot.bot.reads import TELEGRAM
from awgbot.render import device_label


@dataclass(frozen=True)
class Row:
    device: int
    label: str
    gateway: bool


def holder(lent: Lent) -> str:
    """Как звать держателя на кнопке: подпись его учётки Telegram, пока её нет — имя профиля."""
    label = next((b.label for b in lent.holder.bindings if b.provider == TELEGRAM and b.label), "")
    return label or lent.holder.name


def rows(devices: Sequence[Device], usage: Sequence[DeviceUsage], closures: Sequence[DeviceClosure],
         lent: Sequence[Lent]) -> list[Row]:
    """Ряды устройств в порядке ответа: значок по причинам закрытия и связи, держатель у переданного."""
    online = {int(u.device) for u in usage if u.online}
    reasons_of = {int(c.device): frozenset(c.reasons) for c in closures}
    holders = {int(x.device.id): holder(x) for x in lent}
    return [Row(int(d.id), device_label.label(
                device_label.title(d.name, foreign=d.foreign, address=d.address),
                device_label.icon(gateway=d.gateway, reasons=reasons_of.get(int(d.id), frozenset()),
                                  handover=d.handover, online=int(d.id) in online),
                gateway=d.gateway, keyless=not d.keyed, holder=holders.get(int(d.id), "")), d.gateway)
            for d in devices]


def ordered(rows: Iterable[Row]) -> list[Row]:
    """Шлюзы — вверху; прочий порядок — как пришёл."""
    return sorted(rows, key=lambda r: 0 if r.gateway else 1)


def button(row: Row) -> tuple[str, DeviceCB]:
    return row.label, DeviceCB(action="open", device_id=row.device)


__all__ = ["Row", "button", "holder", "ordered", "rows"]
