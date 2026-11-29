"""_merge.py — шаги слияния восстанавливаемой копии у слотов.

Ранний шаг (до шагов всех модулей): на другой линии основа — копия, и строки её слотов, которые не встают
из копии, уходят раньше записей устройств. Запись копии, которую снимает перенос устройств текущего
слота или которая не встаёт из-за адреса, уходит через `Lifecycle.device_leaving`, и под живой строкой
слота это было бы снятием слота — журнал снятых, ключи слота прочь, вызов службы хоста. Слот этот не
снимается человеком: строка копии просто заменяется живой или уходит вслед за живой базой.

Какие строки: слоты, снятые после копии (`gone`), — всегда; текущие (`live`, `added`) — когда живая
читается и их устройства переносятся (не читается — переноса нет, строки копии остаются). Без журнала
снятых и без снятия ключей слота: ключи ведёт читатель правил ядра. Устройство снятого слота остаётся
устройством своего владельца без признака шлюза (признак — и на второй записи пары). На той же линии
основа — живая, строк копии в ней нет — шага нет.
"""
from __future__ import annotations

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.merging import Merging
from awgbot.agent.slots._ctx import Ctx

MOVED = ("live", "added")                     # судьбы слотов, чьи устройства переносятся из живой


def early(ctx: Ctx, m: Merging) -> None:
    if m.same:
        return
    moved = m.other is not None
    with ctx.store.tx():
        for n, fate in sorted(m.fates.items()):
            if fate != "gone" and not (moved and fate in MOVED):
                continue
            row = ctx.store.rows.get(n)
            if row is None:
                continue
            ctx.store.rows.delete(n)
            if fate == "gone":
                ctx.devices.gateway_put(DeviceId(row.device), False)


__all__ = ["MOVED", "early"]
