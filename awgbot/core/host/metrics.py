"""metrics.py — замеры хоста и факт загрузки: чтения `/proc`, `/sys` и файловых систем.

Агент файлов ядра не читает: сырые замеры отдаёт служба хоста одним чтением, проценты,
пороги, загрузку процессора (разница к прежнему замеру, первое чтение — прогрев) считает
вызывающий. Чего не прочитать — `None` в своём поле; отказа нет, пока прочиталось хоть
что-то.

Загрузка хоста — по идентификатору загрузки ядра (`boot_id`), а не по аптайму: он меняется
ровно один раз — при перезагрузке; момент загрузки — `btime` из `/proc/stat` (момент «сейчас
минус аптайм» дрожит на секунды между чтениями).

Носители (`disks`): смонтированные файловые системы с данными — корень первым, остальные по
точке монтирования; одно устройство — один раз (bind-монтирования не повторяются);
загрузочный раздел, snap и слои контейнеров — не носители. Занято — блоки минус свободные
(как у df).
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime
from typing import Callable, Final

from awgbot.core.host._res import BOARD_MODEL, BOOT_ID, DEV_BLOCK, MEMINFO, MOUNTS, PROC_STAT, SOC_TEMP, UPTIME
from awgbot.core.host.model import DEV, DISKS, PATH, Boot, CpuTicks, DiskUse, Metrics
from awgbot.core.os.host import Host, read_failed
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes, Moment, Seconds

_DISK_FS: Final = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "vfat", "exfat", "ntfs", "ntfs3",
                             "zfs", "jfs"})
_DISK_SKIP: Final = ("/boot", "/snap", "/var/lib/docker", "/run", "/dev", "/sys", "/proc")
_PART: Final = re.compile(r"^(/dev/(?:mmcblk\d+|nvme\d+n\d+))p\d+$")
_BOOT_ID: Final = re.compile(r"[0-9a-f-]{1,64}")
_BOARD: Final = "raspberry pi"                       # платы со словом питания (`host.throttled`)
_TEXT_MAX: Final = 64 * 1024                         # байт файла ядра, читаемого целиком


def moment(ts: float) -> Moment:
    """Момент в форме провода: местное время хоста до секунд со смещением."""
    return Moment(datetime.fromtimestamp(int(ts)).astimezone().isoformat(timespec="seconds"))


def cpu_of(text: str) -> CpuTicks | None:
    """Агрегатная строка `cpu` из `/proc/stat`: занято и всего тиков (простой — idle + iowait)."""
    parts = text.split("\n", 1)[0].split()
    if len(parts) < 5 or parts[0] != "cpu" or not all(p.isdigit() for p in parts[1:]):
        return None
    vals = [int(x) for x in parts[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return CpuTicks(sum(vals) - idle, sum(vals))


def btime_of(text: str) -> int | None:
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        if key == "btime" and value.strip().isdigit():
            return int(value.strip())
    return None


def meminfo_of(text: str) -> tuple[int | None, int | None]:
    """`MemTotal`, `MemAvailable` в байтах — без свопа: своп на SD-карте — не свободная память."""
    got: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        bits = rest.split()
        if key in ("MemTotal", "MemAvailable") and bits and bits[0].isdigit():
            got[key] = int(bits[0]) * 1024
    return got.get("MemTotal"), got.get("MemAvailable")


def mounts_of(text: str) -> list[tuple[str, str, str]]:
    """Строки `/proc/mounts`: устройство, точка монтирования, вид файловой системы."""
    out: list[tuple[str, str, str]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            out.append((parts[0], parts[1].replace("\\040", " "), parts[2]))
    return out


def block_of(dev: str) -> str:
    """Блочное устройство раздела: /dev/sda2 → /dev/sda, /dev/mmcblk0p2 → /dev/mmcblk0."""
    m = _PART.match(dev)
    return m.group(1) if m else re.sub(r"\d+$", "", dev)


class Meter:
    def __init__(self, host: Host, *, data_dir: str, now: Callable[[], float] = time.time) -> None:
        """`data_dir` — каталог данных агента: его файловая система — поле `data`."""
        self._host: Final = host
        self._data: Final = data_dir
        self._now: Final = now

    def boot(self) -> Boot:
        try:
            ident = self._host.read(BOOT_ID, limit=256).decode("ascii", "replace").strip()
        except OSError as e:
            raise read_failed(BOOT_ID, e) from None
        try:
            at = btime_of(self._host.read(PROC_STAT, limit=_TEXT_MAX).decode("ascii", "replace"))
        except OSError as e:
            raise read_failed(PROC_STAT, e) from None
        if _BOOT_ID.fullmatch(ident) is None:
            raise ApiError("failed", {"why": "read", "path": BOOT_ID})
        if at is None:
            raise ApiError("failed", {"why": "read", "path": PROC_STAT})
        return Boot(ident, moment(at))

    def metrics(self) -> Metrics:
        stat = self._text(PROC_STAT)
        mem = self._text(MEMINFO)
        mounts = mounts_of(self._text(MOUNTS) or "")
        total, avail = meminfo_of(mem) if mem is not None else (None, None)
        uptime = self._text(UPTIME)
        temp = self._text(SOC_TEMP)
        model = self._text(BOARD_MODEL)
        root = self._use("/", "/")
        got = Metrics(
            cpu=cpu_of(stat) if stat is not None else None,
            ram_total=Bytes(total) if total is not None else None,
            ram_available=Bytes(avail) if avail is not None else None,
            root=root,
            data=self._use(self._data, _mount_of(self._data, mounts)),
            disks=self._disks(mounts),
            uptime=_uptime(uptime),
            root_dev=self._root_dev(mounts),
            soc_temp_mc=int(temp.strip()) if temp is not None and temp.strip().lstrip("-").isdigit() else None,
            board=model is not None and _BOARD in model.lower(),
            at=moment(self._now()),
        )
        if (got.cpu, got.ram_total, got.root, got.uptime) == (None, None, None, None) and not got.disks:
            raise ApiError("failed", {"why": "read", "path": PROC_STAT})
        return got

    # ── чтения ───────────────────────────────────────────────────────────────
    def _text(self, path: str) -> str | None:
        try:
            return self._host.read(path, limit=_TEXT_MAX).decode("utf-8", "replace")
        except (OSError, ApiError):
            return None

    def _use(self, path: str, mount: str) -> DiskUse | None:
        try:
            sp = self._host.space(path)
        except ValueError:                                 # путь не по форме (окружение)
            return None
        if sp is None or sp.blocks <= 0:
            return None
        # доступное — то, что видит непривилегированный процесс: резерв суперпользователя (обычно 5 %)
        # в него не входит, поэтому занятое и доступное в сумме дают меньше «всего»
        return DiskUse(mount[:PATH], Bytes(sp.blocks * sp.frsize), Bytes((sp.blocks - sp.free) * sp.frsize),
                       Bytes(max(0, sp.avail) * sp.frsize))

    def _disks(self, mounts: list[tuple[str, str, str]]) -> tuple[DiskUse, ...]:
        seen: set[str] = set()
        out: list[DiskUse] = []
        for dev, mnt, fs in mounts:
            if not dev.startswith("/dev/") or fs not in _DISK_FS or dev in seen or not mnt.startswith("/"):
                continue
            if mnt != "/" and any(mnt == p or mnt.startswith(p + "/") for p in _DISK_SKIP):
                continue
            use = self._use(mnt, mnt) if len(mnt) <= PATH else None
            if use is None:
                continue
            seen.add(dev)
            out.append(use)
        out.sort(key=lambda d: (d.mount != "/", d.mount))
        return tuple(out[:DISKS])

    def _root_dev(self, mounts: list[tuple[str, str, str]]) -> str | None:
        """Блочное устройство корня (аргумент `smart`); корень не на блочном устройстве
        (overlay, zram) — `None`. `/dev/root` ядра — настоящее имя через номер устройства в sysfs."""
        for dev, mnt, _fs in mounts:
            if mnt != "/" or not dev.startswith("/dev/"):
                continue
            if dev == "/dev/root":
                sp = self._host.space("/")
                if sp is None:
                    return None
                key = f"{os.major(sp.dev)}:{os.minor(sp.dev)}"
                target = self._host.link(f"{DEV_BLOCK}/{key}")
                name = os.path.basename(target or "")
                if not name or name == key:
                    return None
                dev = f"/dev/{name}"
            got = block_of(dev)
            return got if len(got) <= DEV else None
        return None


def _mount_of(path: str, mounts: list[tuple[str, str, str]]) -> str:
    """Точка монтирования файловой системы пути: самая длинная, что его накрывает."""
    best = "/"
    for _dev, mnt, _fs in mounts:
        if (path == mnt or path.startswith(mnt.rstrip("/") + "/")) and len(mnt) > len(best):
            best = mnt
    return best


def _uptime(text: str | None) -> Seconds | None:
    try:
        return Seconds(int(float((text or "").split()[0])))
    except (ValueError, IndexError):
        return None


__all__ = ["Meter", "moment"]
