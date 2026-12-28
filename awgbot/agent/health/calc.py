"""calc.py — проценты ресурсов из сырых замеров службы хоста и форма записи последнего замера.

Служба хоста отдаёт счётчики и байты; процент, округление и порог — здесь. Загрузка процессора —
по двум замерам тиков: доля занятых тиков между ними. Проценты считаются, как прежде: сначала до
десятой доли, затем целым для показа (`{:.0f}`) и в сотых для сравнения с порогом.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Final

from awgbot.agent.health.model import Disk, HostName, Load, Percent, Resources
from awgbot.core.host.model import CpuTicks, DiskUse, Metrics
from awgbot.proto.types import Bytes, Moment, Seconds

MB: Final = 1024 * 1024


def load(value: float | None) -> Load | None:
    """Процент — в загрузку договора: целым, как его пишут человеку, и в сотых долях для порога."""
    if value is None:
        return None
    shown: Percent = min(100, max(0, int(f"{value:.0f}")))
    # процент уже округлён до десятых: `int(79.6 * 100)` в двоичной дроби — 7959, отсюда round
    return Load(shown=shown, centi=min(10_000, max(0, int(round(value * 100)))))


def cpu(before: CpuTicks, after: CpuTicks) -> Load | None:
    """Загрузка процессора между двумя замерами тиков; тики не прибавились — данных нет."""
    busy, total = after.busy - before.busy, after.total - before.total
    if total <= 0 or busy < 0:
        return None
    return load(round(100.0 * busy / total, 1))


def ram(m: Metrics) -> Load | None:
    """Занятость памяти по доступной (без свопа: своп на карте памяти — не свободная память)."""
    if not m.ram_total or m.ram_available is None:
        return None
    return load(round(100.0 * (1 - m.ram_available / m.ram_total), 1))


def disk(m: Metrics) -> Load | None:
    """Занятость файловой системы каталога данных агента (как у df: блоки минус свободные)."""
    fs = m.data
    if fs is None or fs.total <= 0:
        return None
    return load(round(100.0 * fs.used / fs.total, 1))


def free_mb(fs: DiskUse) -> int:
    """Доступно без резерва суперпользователя — столько достанется агенту."""
    return max(0, int(fs.avail)) // MB


def resources(m: Metrics, cpu_load: Load | None, at: Moment, hostname: HostName | None) -> Resources:
    return Resources(cpu=cpu_load, ram=ram(m), disk=disk(m), disk_avail=None if m.data is None else m.data.avail,
                     ram_total=m.ram_total, ram_available=m.ram_available,
                     disks=[Disk(mount=d.mount, total=d.total, used=d.used) for d in m.disks],
                     uptime=m.uptime, hostname=hostname, at=at, fresh=True)


# ── запись последнего замера (`st_health.host_metrics`) ──────────────────────

def _load_out(v: Load | None) -> list[int] | None:
    return None if v is None else [int(v.shown), int(v.centi)]


def encode(r: Resources) -> str:
    return json.dumps({"cpu": _load_out(r.cpu), "ram": _load_out(r.ram), "disk": _load_out(r.disk),
                       "disk_avail": r.disk_avail, "ram_total": r.ram_total, "ram_available": r.ram_available,
                       "disks": [[d.mount, int(d.total), int(d.used)] for d in r.disks],
                       "uptime": r.uptime, "hostname": r.hostname, "at": r.at}, ensure_ascii=False, separators=(",", ":"))


def _int(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _name_in(v: object) -> HostName | None:
    # запись прежнего вида поля не знает; длина — по договору, иначе замер не прошёл бы провод
    return v[:64] if isinstance(v, str) and v else None


def _load_in(v: object) -> Load | None:
    if not isinstance(v, list) or len(v) != 2:
        return None
    shown, centi = _int(v[0]), _int(v[1])
    if shown is None or centi is None or shown > 100 or centi > 10_000:
        return None
    return Load(shown=shown, centi=centi)


def decode(raw: str | None) -> Resources | None:
    """Последний замер из записи; записи нет или она не по форме — `None`. Свежесть в запись не идёт: её считает
    читающий по возрасту `at`, здесь — `False`."""
    if not raw:
        return None
    try:
        got = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(got, dict) or not isinstance(got.get("at"), str) or not got["at"]:
        return None
    disks: list[Disk] = []
    for d in got.get("disks") or ():
        if isinstance(d, list) and len(d) == 3 and isinstance(d[0], str):
            total, used = _int(d[1]), _int(d[2])
            if total is not None and used is not None:
                disks.append(Disk(mount=d[0], total=Bytes(total), used=Bytes(used)))
    ram_total, ram_available, uptime = _int(got.get("ram_total")), _int(got.get("ram_available")), _int(got.get("uptime"))
    avail = _int(got.get("disk_avail"))
    return Resources(cpu=_load_in(got.get("cpu")), ram=_load_in(got.get("ram")), disk=_load_in(got.get("disk")),
                     disk_avail=None if avail is None else Bytes(avail),
                     ram_total=None if ram_total is None else Bytes(ram_total),
                     ram_available=None if ram_available is None else Bytes(ram_available),
                     disks=disks, uptime=None if uptime is None else Seconds(uptime),
                     hostname=_name_in(got.get("hostname")), at=Moment(got["at"]), fresh=False)


def mark(keys: Iterable[str]) -> str:
    """Отметка набора замечаний: тот же набор — та же отметка, порядок не важен."""
    return hashlib.sha256(json.dumps(sorted(keys), ensure_ascii=False).encode()).hexdigest()[:12]


__all__ = ["cpu", "decode", "disk", "encode", "free_mb", "load", "mark", "ram", "resources"]
