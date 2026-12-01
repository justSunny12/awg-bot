"""Модель хоста сервера для стенда экранов: состояние хоста и ответы службы хоста функциями над ним.

Мир стенда — состояние, а не порядок вызовов: агент спрашивает службу хоста сколько хочет и в каком хочет
порядке, ответ — из состояния на момент вызова. Операции, которые сценарии не зовут, не заданы: такой вызов —
`Unprogrammed` с именем операции (провал), а не выдуманный ответ.

Отвечаются только операции, которые зовут сценарии стенда; список растёт вместе со сценариями разделов.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from awgbot.core.host.model import CpuTicks, DiskUse, HostPath, Metrics
from awgbot.proto.types import Bytes, Moment, Seconds
from tests5.kit.host import FakeHost

# операции службы хоста, на которые модель отвечает (имя «модуль.операция» → метод модели)
ANSWERS: dict[str, str] = {"host.metrics": "metrics"}


@dataclass
class ServerHost:
    """Состояние хоста сервера: замер — тики процессора, память, носители (точка монтирования → всего, занято) и
    время с загрузки. Интерфейс AWG и его пиры добавит первый сценарий, которому они нужны."""
    cpu_busy: int = 70                          # тики процессора с загрузки: загрузку агент считает по двум замерам
    cpu_total: int = 1000
    ram_total: int | None = 2 * 2 ** 30         # None — не прочиталось
    ram_available: int | None = 1536 * 2 ** 20
    disks: dict[str, tuple[int, int]] = field(default_factory=lambda: {"/": (40 * 2 ** 30, 8 * 2 ** 30)})
    uptime: int | None = 3 * 86400              # секунды с загрузки
    moment: Callable[[], str] | None = None     # часы мира строкой хранения: момент замера

    def fake(self) -> FakeHost:
        """Подставная служба хоста, отвечающая из этого состояния."""
        host = FakeHost()
        for op, method in ANSWERS.items():
            host.answer_with(op, getattr(self, method))
        return host

    # ── ответы ──────────────────────────────────────────────────────────────
    def _disk(self, mount: str) -> DiskUse:
        total, used = self.disks[mount]
        return DiskUse(mount=HostPath(mount), total=Bytes(total), used=Bytes(used), avail=Bytes(total - used))

    def metrics(self) -> Metrics:
        """`host.metrics`: носители — корень первым; датчика температуры и платы со словом питания нет."""
        mounts = sorted(self.disks, key=lambda m: (m != "/", m))
        root = self._disk("/") if "/" in self.disks else None
        assert self.moment is not None, "модель хоста без часов мира: настоящих часов у стенда нет"
        return Metrics(cpu=CpuTicks(busy=self.cpu_busy, total=self.cpu_total),
                       ram_total=None if self.ram_total is None else Bytes(self.ram_total),
                       ram_available=None if self.ram_available is None else Bytes(self.ram_available),
                       root=root, data=root, disks=tuple(self._disk(m) for m in mounts),
                       uptime=None if self.uptime is None else Seconds(self.uptime), root_dev=None,
                       soc_temp_mc=None, board=False, at=Moment(self.moment()))


__all__ = ["ANSWERS", "ServerHost"]
