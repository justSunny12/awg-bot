"""
hostmetrics.py — локальные метрики железа co-located хоста (CPU/RAM/диск).

Бот живёт на том хосте, метрики которого показывает (ВПС с сервером AWG или
шлюз), поэтому метрики читаем напрямую из /proc и statvfs — без агента, сети,
подписи и «возраста стука». Источник всегда свежий: снимок обновляет монитор планировщика каждый свой тик.

Формат хранения в server_state (ключ host_metrics) совместим с прежним:
{"cpu": float|None, "ram": float|None, "disk": float|None, "ts": iso} — инфобокс
и ресурс-алерты (services.check_resource_alerts) работают без изменений.

Питание (read_pi_throttled) — только на Raspberry Pi: модель из
/proc/device-tree/model (is_raspberry_pi); на другом устройстве питания нет
ни в строках, ни в алертах.

Что читается файлом (/proc, sysfs, statvfs) — читается здесь. Вердикт SMART и
слово питания у `vcgencmd` даёт только программа с правами: её запускает
служба хоста (`infra/hostfacts`), процессов у этого модуля нет.
"""
from __future__ import annotations

import json
import pathlib
import logging
import os
import time

from awgbot.util import timeutil

log = logging.getLogger("awgbot.hostmetrics")

STATE_METRICS = "host_metrics"                # JSON последнего снимка метрик

_CPU_SAMPLE_SECONDS = 0.25                    # окно замера CPU (двойное чтение /proc/stat)


def _read_proc_stat() -> tuple[int, int] | None:
    """(busy, total) джиффи из агрегатной строки cpu в /proc/stat."""
    try:
        with open("/proc/stat", encoding="ascii") as f:
            line = f.readline()
    except OSError:
        return None
    parts = line.split()
    if not parts or parts[0] != "cpu" or len(parts) < 5:
        return None
    vals = [int(x) for x in parts[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)     # idle + iowait
    total = sum(vals)
    return total - idle, total


_last_cpu_stat: tuple[int, int] | None = None
_cpu_probe = False                            # read_cpu: замер этого вызова — проба первого вызова процесса
_cpu_warm = False                             # итог последнего read_cpu (cpu_warmup)


def read_cpu_percent() -> float | None:
    """Загрузка CPU, %: дельта busy/total к ПРЕДЫДУЩЕМУ чтению /proc/stat —
    среднее за интервал между вызовами (у тика это 3 минуты), без sleep.
    Раньше замер спал 0.25 с и показывал, что попало в эти четверть секунды.
    Первый вызов после старта — короткая проба с паузой, базы ещё нет
    (прогрев — см. read_cpu)."""
    global _last_cpu_stat, _cpu_probe
    a = _last_cpu_stat
    if a is None:
        a = _read_proc_stat()
        if a is None:
            return None
        _cpu_probe = True
        time.sleep(_CPU_SAMPLE_SECONDS)
    b = _read_proc_stat()
    if b is None:
        return None
    _last_cpu_stat = b
    dbusy, dtotal = b[0] - a[0], b[1] - a[1]
    if dtotal <= 0:
        return None
    return round(100.0 * dbusy / dtotal, 1)


def read_cpu() -> tuple[float | None, bool]:
    """(загрузка CPU, прогрев): прогрев — замер этого вызова был пробой первого
    вызова процесса — четверть секунды во время его же старта (импорты, база,
    сверки), заведомо выше обычного. Такой замер показывают, но в счёт тревог
    не берут — прогрев одного такта: при частых перезапусках из одних таких
    замеров складывались тревога и её отбой. Отметка — этого вызова, а не
    прошлых: read_cpu_percent, подменённый в тестах, прогрева не даёт."""
    global _cpu_probe, _cpu_warm
    _cpu_probe = False
    cpu = read_cpu_percent()
    _cpu_warm = _cpu_probe and cpu is not None           # замера нет — нечего и прогревать
    return cpu, _cpu_warm


def cpu_warmup() -> bool:
    """Прогрев по последнему read_cpu (его зовёт и collect): тревогам этого такта — мимо."""
    return _cpu_warm


def read_ram_percent() -> float | None:
    """Занятость RAM, % — тот же разбор, что у read_ram()."""
    r = read_ram()
    return None if r is None else r[0]


def read_ram() -> tuple[float, int] | None:
    """(занято %, свободно МБ) по MemAvailable — БЕЗ свопа: своп на SD-карте
    Pi — это не «свободная память», а способ убить карту."""
    total = avail = None
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    avail = int(line.split()[1])
                if total is not None and avail is not None:
                    break
    except OSError:
        return None
    if not total or avail is None:
        return None
    return round(100.0 * (1 - avail / total), 1), avail // 1024


def read_ram_mb() -> tuple[int, int] | None:
    """(занято МБ, всего МБ) по MemTotal/MemAvailable — для строки «RAM занято/всего»."""
    total = avail = None
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    avail = int(line.split()[1])
                if total is not None and avail is not None:
                    break
    except OSError:
        return None
    if not total or avail is None:
        return None
    return (total - avail) // 1024, total // 1024


def read_disk(path: str = "/") -> tuple[float, float] | None:
    """(занято %, свободно ГБ) корневой ФС: свободно — f_bavail, то есть
    доступное НЕ-root пользователю; резерв ext4 в «свободно» не входит."""
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    if st.f_blocks <= 0:
        return None
    used = st.f_blocks - st.f_bfree
    return (round(100.0 * used / st.f_blocks, 1),
            round(st.f_bavail * st.f_frsize / 1024 ** 3, 1))


_DISK_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "vfat", "exfat", "ntfs", "ntfs3", "zfs", "jfs"}
_DISK_SKIP = ("/boot", "/snap", "/var/lib/docker", "/run", "/dev", "/sys", "/proc")


def read_disks(mounts: str = "/proc/mounts") -> list[dict]:
    """Смонтированные носители для панели: [{mount, used_gb, total_gb}], корень
    первым, остальные по точке монтирования; одно устройство — один раз
    (bind-монтирования не повторяются); загрузочный раздел, snap и слои
    контейнеров — не носители. Занято — f_blocks − f_bfree (как у df),
    ГБ — 1024³, с одним знаком."""
    seen: set[str] = set()
    out: list[dict] = []
    try:
        with open(mounts, encoding="utf-8") as f:
            rows = [ln.split() for ln in f]
    except OSError:
        return out
    for parts in rows:
        if len(parts) < 3:
            continue
        dev, mnt, fs = parts[0], parts[1], parts[2]
        if not dev.startswith("/dev/") or fs not in _DISK_FS or dev in seen:
            continue
        if mnt != "/" and any(mnt == p or mnt.startswith(p + "/") for p in _DISK_SKIP):
            continue
        try:
            st = os.statvfs(mnt)
        except OSError:
            continue
        if st.f_blocks <= 0:
            continue
        seen.add(dev)
        total = st.f_blocks * st.f_frsize / 1024 ** 3
        used = (st.f_blocks - st.f_bfree) * st.f_frsize / 1024 ** 3
        out.append({"mount": mnt, "used_gb": round(used, 1), "total_gb": round(total, 1)})
    out.sort(key=lambda d: (d["mount"] != "/", d["mount"]))
    return out


def read_uptime_seconds() -> int | None:
    try:
        with open("/proc/uptime", encoding="ascii") as f:
            return int(float(f.read().split()[0]))
    except (OSError, ValueError, IndexError):
        return None


def root_block_device(mounts: str = "/proc/mounts") -> str:
    """Блочное устройство, на котором смонтирован корень: /dev/sda2 → /dev/sda,
    /dev/mmcblk0p2 → /dev/mmcblk0, /dev/nvme0n1p2 → /dev/nvme0n1. Пусто — не
    нашли (overlay, zram, что угодно)."""
    import re
    try:
        with open(mounts, encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "/" and parts[0].startswith("/dev/"):
                    dev = parts[0]
                    if dev == "/dev/root":
                        # ядро показывает корень как /dev/root: настоящее имя —
                        # через номер устройства в sysfs (…/block/8:2 → sda2)
                        dev = _resolve_dev_root() or ""
                        if not dev:
                            return ""
                    m = re.match(r"^(/dev/(?:mmcblk\d+|nvme\d+n\d+))p\d+$", dev)
                    if m:
                        return m.group(1)
                    return re.sub(r"\d+$", "", dev)
    except OSError:
        pass
    return ""


def _resolve_dev_root() -> str:
    try:
        st = os.stat("/")
        major, minor = os.major(st.st_dev), os.minor(st.st_dev)
        name = os.path.basename(os.path.realpath(f"/sys/dev/block/{major}:{minor}"))
        return f"/dev/{name}" if name and name != f"{major}:{minor}" else ""
    except OSError:
        return ""


def read_smart_health(dev: str | None = None) -> str | None:
    """Вердикт SMART корневого диска: "OK" / "FAIL" / None (нечем или не о чем:
    SD-карты SMART не отдают, smartctl может не стоять; служба хоста не
    ответила — тоже None). None — не «всё хорошо», а «не смотрели», и панель
    такую строку не рисует. Вердикт служба хоста берёт по битам кода возврата
    smartctl, не по слову «failed» в выводе: ошибка открытия устройства тоже
    пишет «failed», и панель показывала SMART FAIL здоровому диску."""
    dev = dev or root_block_device()
    if not dev or dev.startswith("/dev/mmcblk"):
        return None
    from awgbot.infra import hostfacts
    return hostfacts.smart(dev)


def read_disk_percent(path: str = "/") -> float | None:
    """Занятость диска, % — тот же разбор, что у read_disk()."""
    r = read_disk(path)
    return None if r is None else r[0]


# Биты get_throttled, значимые для живучести шлюза (официальная карта Raspberry
# Pi). Нижние — «прямо сейчас», верхние — «случалось с загрузки»: для алерта
# важны текущие, для панели — и история тоже.
_THROTTLE_BITS_NOW = {0: "недонапряжение", 1: "частота ограничена", 2: "троттлинг"}
_THROTTLE_BITS_EVER = {16: "недонапряжение случалось", 17: "частота ограничивалась",
                       18: "троттлинг случался"}


_THROTTLED_SYSFS = "/sys/devices/platform/soc/soc:firmware/get_throttled"


def _read_throttled_sysfs(path: str = _THROTTLED_SYSFS) -> int | None:
    """То же слово состояния из sysfs (Pi 4/5, прошивка отдаёт hex — с «0x»
    или без): чтение файла вместо запуска vcgencmd на каждый тик. None — файла
    нет (не Pi или старая прошивка) — тогда vcgencmd у службы хоста."""
    try:
        raw = pathlib.Path(path).read_text(encoding="ascii").strip()
        return int(raw[2:] if raw.lower().startswith("0x") else raw, 16)
    except (OSError, ValueError):
        return None


_PI_MODEL = "/proc/device-tree/model"


def is_raspberry_pi() -> bool:
    """Raspberry Pi ли это: по модели из device-tree (один раз за процесс). Не Pi —
    питание не смотрим вовсе: ни строк, ни алертов."""
    global _is_pi
    if _is_pi is None:
        try:
            _is_pi = "raspberry pi" in pathlib.Path(_PI_MODEL).read_bytes().decode(errors="replace").lower()
        except OSError:
            _is_pi = False
    return _is_pi


_is_pi: bool | None = None


def read_pi_throttled() -> dict | None:
    """Состояние питания/троттлинга Raspberry Pi: sysfs, без него — vcgencmd
    у службы хоста.

    None — не Pi, vcgencmd недоступен или служба хоста не ответила: отличать
    «всё хорошо» от «нечем посмотреть» обязателен именно вызывающий, поэтому
    наружу не 0, а None.
    Недонапряжение — классическая тихая смерть Pi: внешне работает, под
    нагрузкой виснет, и связать это с блоком питания неоткуда.
    """
    if not is_raspberry_pi():
        return None
    raw = _read_throttled_sysfs()
    if raw is None:
        from awgbot.infra import hostfacts
        raw = hostfacts.throttled()
        if raw is None:
            return None
    now = [t for bit, t in _THROTTLE_BITS_NOW.items() if raw & (1 << bit)]
    ever = [t for bit, t in _THROTTLE_BITS_EVER.items() if raw & (1 << bit)]
    return {"raw": raw, "now": now, "ever": ever}


def read_soc_temp() -> float | None:
    """Температура SoC, °C. Через sysfs, а не vcgencmd: файл есть на любом
    линуксе с thermal-зоной, и агент остаётся полезным не только на Pi."""
    try:
        raw = pathlib.Path("/sys/class/thermal/thermal_zone0/temp").read_text()
        return int(raw.strip()) / 1000.0
    except Exception:                                  # noqa: BLE001
        return None


def collect() -> dict:
    """Снимок {cpu, ram, disk} (float % или None по каждому ресурсу) плюс
    ram_free_mb, ram_used_mb, ram_total_mb и disks ([[занято ГБ, всего ГБ, точка], …] для строк панели).
    Блокирующий (CPU-замер) — через asyncio.to_thread."""
    ram = read_ram()
    ram_mb = read_ram_mb()
    cpu, _warm = read_cpu()                    # прогрев — cpu_warmup(), мимо снимка: снимок идёт в БД и канал
    return {"cpu": cpu,
            "ram": ram[0] if ram else None,
            "ram_free_mb": ram[1] if ram else None,
            "ram_used_mb": ram_mb[0] if ram_mb else None,
            "ram_total_mb": ram_mb[1] if ram_mb else None,
            "disk": read_disk_percent(),
            "disks": [[d["used_gb"], d["total_gb"], d["mount"]] for d in read_disks()]}


def collect_and_store(db) -> dict:
    """Снять метрики локально и записать снимок в state. Возвращает снимок
    (для гистерезиса ресурс-алертов)."""
    m = collect()
    db.set_state(STATE_METRICS, json.dumps(
        {**m, "ts": timeutil.to_iso(timeutil.now())}))
    return m


def get_host_metrics(db) -> dict | None:
    """Последний снимок {cpu,ram,disk,ram_free_mb,ram_used_mb,ram_total_mb,disks,ts,age_seconds} или None."""
    raw = db.get_state(STATE_METRICS)
    if not raw:
        return None
    try:
        snap = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    ts = snap.get("ts")
    snap["age_seconds"] = (timeutil.elapsed(timeutil.parse_iso(ts))
                           if ts else None)
    return snap


__all__ = ["collect", "collect_and_store", "get_host_metrics", "STATE_METRICS",
           "read_pi_throttled", "read_soc_temp", "read_ram", "read_ram_mb", "read_disk", "read_disks",
           "read_uptime_seconds", "root_block_device", "read_smart_health",
           "read_cpu_percent", "read_cpu", "cpu_warmup", "read_ram_percent", "read_disk_percent"]
