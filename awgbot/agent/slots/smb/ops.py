"""ops.py — «SMB в туннеле» и резолвер администратора: исполнитель с прежними именами.

Часть исполнителя канала (`chan/ops.py`): то же хранилище, часы и порты; тела —
`_smb` (тумблер, файл записей) и `_admindns` (старт и здоровье резолвера).
Последний отказ файла записей живёт в памяти процесса: тот же файл после
отказа не пробуется каждый такт.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.slots.chan._ports import Gw
from awgbot.agent.slots.smb import _admindns, _smb

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


class Smb:
    def __init__(self, chan: "Chan") -> None:
        self.c: Final = chan
        self.fail: Rec = {}                              # {"digest", "text", "at": monotonic} последнего отказа

    def on(self) -> bool:
        return _smb.on(self.c)

    def unavailable(self) -> str:
        return _smb.unavailable(self.c)

    def put(self, on: bool) -> bool:
        return _smb.put(self.c, on)

    def items(self) -> list[Rec]:
        return _smb.items(self.c)

    def nets(self) -> list[str]:
        return _smb.nets(self.c)

    def sync(self, force: bool = False) -> bool:
        return _smb.sync(self.c, force)

    def slot(self, gw: Gw) -> bool:
        return _smb.slot(self.c, gw)

    def dns_ensure(self) -> None:
        _admindns.ensure(self.c)

    def dns_fail_set(self, value: str) -> None:
        _admindns.fail_set(self.c, value)

    def dns_health_tick(self) -> list[Notification]:
        return _admindns.health_tick(self.c)

    def dns_alert_put(self, value: str) -> None:
        _admindns.alert_put(self.c, value)
