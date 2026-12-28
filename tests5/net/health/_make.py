"""Как тесты поднимают модуль `health` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `health/build.py::build(base, …) -> Built[Api]`; соседей-модулей у `health` нет; служба хоста — операции `host.boot`, `host.metrics`, `host.awg_module`, `host.throttled`,
`host.smart`, `host.kernels`; такт `health.measure`, шаг старта `health.boot_seen`, действия после
доставки `health.resource_armed` / `health.resource_disarmed`, замечание `disk_low`.

Догадки (на стыке правится только этот файл):
- `health.build.build(base, *, host, sleep)` (докстрока `build.py`): `sleep` — пауза окна замера процессора;
  стенд даёт свою, которая только записывает просьбу (`st.slept`), — настоящих ожиданий в тестах нет;
- сторона хоста — `health._host.core.Core(host_client)`;
- `hostname` — имя машины для замера ресурсов (докстрока `build.py`); стенд даёт своё (`HOSTNAME`), чтобы замер
  не зависел от машины, где идут тесты;
- `period` — период такта `monitor` в секундах (докстрока `build.py`); стенд даёт умолчание настройки
  планировщика (`PERIOD_S`);
- юниты частей (`unit.state`), где тест молчит, — работают и включены на автозагрузку: замечание о них
  проверяют свои тесты, остальным оно не мешает;
- «перезапуск процесса» — повторная сборка над той же базой (новый исполнитель, то же ядро);
- действие после доставки получает строку очереди (`kernel.events.Row`) выпущенного события: вариант —
  ресурс, поля — как у выпуска.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from awgbot.agent.kernel.events import Row
from awgbot.core.host.model import CpuTicks, DiskUse, Kernels, Metrics
from awgbot.core.unit.model import UnitState
from awgbot.proto.eventq import To
from tests5.kit import FakeClock, FakeHost, Stand, stand
from tests5.kit.clock import T0

GB = 1024 ** 3
MB = 1024 ** 2
HOSTNAME = "awg-node-1"
PERIOD_S = 180                                   # период такта `monitor` (умолчание `app.scheduler.monitor_minutes`)


def health_stand(tmp_path: str | Path, *, host: FakeHost | None = None, role: str = "server",
                 settings: dict[str, object] | None = None, clock: FakeClock | None = None,
                 hostname: Callable[[], str] = lambda: HOSTNAME) -> Stand:
    """Модуль health своей сборкой над подставной службой хоста (`st.fakehost`)."""
    from awgbot.agent.health import build as health_build
    from awgbot.agent.health._host import core as health_host
    host = host or FakeHost()
    if not host.programmed("unit.state"):
        host.answer_with("unit.state", lambda name: UnitState("active", "enabled", "success"))
    slept: list[float] = []
    st = stand(health_build.build, "health", tmp_path, role=role, settings=settings,   # type: ignore[arg-type]
               clock=clock, host=health_host.Core(host), sleep=slept.append,
               hostname=hostname)
    st.sched.monitor_s = PERIOD_S
    st.fakehost = host                                         # type: ignore[attr-defined]
    st.hostname = hostname                                     # type: ignore[attr-defined]
    st.slept = slept                                           # type: ignore[attr-defined]
    return st


def gateway_beat(st: Stand) -> None:
    """Замер ресурсов на шлюзе: своего такта у `health` там нет — читает и пишет такт монитора шлюза."""
    st.api.observed(st.api.taken())


def rebuild(st: Stand) -> Any:
    """Перезапуск процесса глазами модуля: новая сборка над той же базой, тем же часам и той же службе хоста."""
    from awgbot.agent.health import build as health_build
    from awgbot.agent.health._host import core as health_host
    made = health_build.build(st.base, host=health_host.Core(st.fakehost),          # type: ignore[attr-defined]
                              sleep=st.slept.append,                                 # type: ignore[attr-defined]
                              hostname=st.hostname)                                  # type: ignore[attr-defined]
    return made[0] if isinstance(made, tuple) else made


def metrics(*, cpu: tuple[int, int] | None = (100, 1000), ram: tuple[int, int] | None = (8 * GB, 6 * GB),
            data: tuple[int, int] | None = (100 * GB, 10 * GB), disks: tuple[DiskUse, ...] | None = None,
            uptime: int | None = 3600, root_dev: str | None = "/dev/mmcblk0", temp_mc: int | None = 48_000,
            board: bool = False, at: str | None = None, avail: int | None = None) -> Metrics:
    """Сырой замер хоста: `cpu` — (занято, всего) тиков с загрузки; `ram` — (всего, доступно); `data` —
    (всего, занято) файловой системы каталога данных агента; `avail` — доступно на ней без резерва
    суперпользователя (не названо — всё незанятое). `None` — поле не прочитано."""
    root = (DiskUse(mount="/", total=data[0], used=data[1],                              # type: ignore[arg-type]
                    avail=data[0] - data[1] if avail is None else avail)                   # type: ignore[arg-type]
            if data is not None else None)
    return Metrics(
        cpu=CpuTicks(busy=cpu[0], total=cpu[1]) if cpu is not None else None,
        ram_total=ram[0] if ram is not None else None,                                    # type: ignore[arg-type]
        ram_available=ram[1] if ram is not None else None,                                # type: ignore[arg-type]
        root=root, data=root,
        disks=disks if disks is not None else ((root,) if root is not None else ()),
        uptime=uptime, root_dev=root_dev, soc_temp_mc=temp_mc, board=board,               # type: ignore[arg-type]
        at=at or T0.isoformat(timespec="seconds"))                                       # type: ignore[arg-type]


def loads(*pcts: float) -> list[Metrics]:
    """Замеры подряд, где процессор (по разнице с прошлым замером), память и диск загружены на `pct` каждого.
    Тики процессора копятся с загрузки: за шаг — 10 000 тиков, из них занято `pct` процентов."""
    out: list[Metrics] = []
    busy = total = 0
    for pct in pcts:
        centi = int(round(pct * 100))                         # сотые процента: доли — целыми, без округления
        total += 10_000
        busy += centi
        out.append(metrics(cpu=(busy, total), ram=(10_000 * MB, (10_000 - centi) * MB),
                           data=(10_000 * MB, centi * MB)))
    return out


def kernels(total: int, names: tuple[str, ...]) -> Kernels:
    return Kernels(total=total, missing=len(names), missing_names=names[:16])


def row(kind: str, variant: str, fields: dict[str, object] | None = None) -> Row:
    """Строка очереди доставленного события — аргумент действия «после доставки»."""
    return Row(seq=1, eid=1, at=T0.isoformat(timespec="seconds"), kind=kind, variant=variant, to=To("admin"),
               urgency="critical", fields=dict(fields or {}))


def ack(st: Stand, name: str, kind: str, variant: str, fields: dict[str, object] | None = None) -> None:
    """Исполнить действие «после доставки» `name` над доставленным событием."""
    st.built.acks[name].run(row(kind, variant, fields))


__all__ = ["GB", "HOSTNAME", "MB", "ack", "gateway_beat", "health_stand", "kernels", "loads", "metrics", "rebuild", "row"]
