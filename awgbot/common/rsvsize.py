"""
rsvsize.py — размеры гостевой зоны резерва: потолки памяти процесса открытия и гостя,
размер хранилища гостя, размер базы основы из слова `pkg`. Чистая арифметика без
хоста — её берут и процесс открытия (tools/rsvopen.py), и бот резерва, и карточка,
и служба хоста (потолок памяти юнита процесса открытия): правило одно на всех;
имена по-прежнему доступны и из `infra/rsvzone.py`.
"""
from __future__ import annotations

_MB = 1024 * 1024
OPEN_MEM_FLOOR_MB = 192          # процесс открытия: прежний потолок — нижняя граница
# Гость — полный процесс агента. Замер RSS на ВМ: агент 212 МБ, бот шлюза 202, гость 193; из них
# ~130 МБ — модели aiogram.types (pydantic), ~20 — aiohttp, ~20 — домен, ~13 — интерпретатор.
# 212 и треть сверху — 288 (прежние 96 вес занижали вдвое: гость замирал на MemoryHigh)
GUEST_PROC_MB = 288
GUEST_MEM_FLOOR_MB = 400         # потолок гостя без базы: (288 + 32) с четвертью; скрипт зоны ниже не ставит
STORE_FLOOR_MB = 32              # хранилище гостя: прежний размер tmpfs — нижняя граница (скрипт зоны ниже не ставит)
STORE_CEIL_MB = 4096             # и верх: больше — заведомо мусор (база бота столько не весит)
PKG_MEM_WARN_BYTES = 64 * _MB    # база основы (без её размера — пакет) больше — карточка резерва предупреждает о памяти


def mb_up(n: int) -> int:
    return -(-max(0, int(n)) // _MB)


def open_memory_mb(pkg_bytes: int, db_bytes: int = 0, rep_bytes: int = 0) -> int:
    """Потолок памяти процесса открытия (tools/rsvopen.py), не меньше прежних 192 МБ:
    128 МБ + 4 × (пакет + снимок `rep.bin`) + 2 × база.

    База — двоичная часть пакета (util/rsvpkg/seal, формат 2) и база снимка: в памяти
    она только сжатой, распаковка идёт потоком прямо в хранилище. Одновременно в памяти:
    файл пакета (и снимка) целиком, срез шифротекста двоичной части и её расшифровка
    (у NaCl — две копии) — до четырёх копий сжатого (пакет ≤ 16 МБ); база в хранилище
    (tmpfs числится в cgroup записавшего, 1 ×) и журнал SQLite поверх неё, когда
    процесс применяет журнал правок (до 1 ×). 128 МБ — интерпретатор с библиотеками,
    кэш SQLite журнала, части-JSON и прочее. `db_bytes` — размер базы основы (поле
    `db_size` слова `pkg`; снимок `rep.bin` новее пакета — больший из двух), 0 — не
    известен; `rep_bytes` — размер файла `rep.bin` (0 — снимка нет)."""
    return max(OPEN_MEM_FLOOR_MB, 128 + 4 * (mb_up(pkg_bytes) + mb_up(rep_bytes)) + 2 * mb_up(db_bytes))


DB_SIZE_CEIL = STORE_CEIL_MB * _MB   # размер базы из слова `pkg` больше — заведомо мусор: не известен


def db_size_of(v: object) -> int:
    """Размер базы основы (несжатой) — из слова `pkg` или записи о пакете `rsv_pkg_in`;
    0 — не известен (пакет прежней основы, мусор)."""
    if isinstance(v, bool):
        return 0
    try:
        n = int(v or 0)                                  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 0
    return n if 0 < n <= DB_SIZE_CEIL else 0


def store_mb(db_bytes: int) -> int:
    """Размер хранилища гостя (tmpfs `RUN_DIR`): до трёх копий базы сразу — `bot.db`,
    `bot.db.prev` (база, подменённая снимком `rep.bin` на старте гостя, остаётся рядом) и
    временная (`rsv-snap-*.db` — копия для снимка `rep.bin`; `.tmp` записи при подмене базы),
    плюс 16 МБ на WAL, списки РФ-доступа, конфиги и сертификат вебхука — 16 МБ + 3 × размер
    базы, не меньше прежних 32 и не больше 4096. `rep.bin` и журнал данных гостя — на диске
    (`VAR_DIR`), в хранилище их нет."""
    return min(STORE_CEIL_MB, max(STORE_FLOOR_MB, 16 + 3 * mb_up(db_bytes)))


def guest_need_mb(db_bytes: int) -> int:
    """Вес гостя в работе: процесс (`GUEST_PROC_MB`) и копия базы в памяти, плюс хранилище
    целиком (`store_mb`): страницы tmpfs числятся в memory cgroup записавшего и без свопа не
    вытесняются. Столько памяти нужно серверу, чтобы принять пользователей (`compat.zone_why`)."""
    return GUEST_PROC_MB + mb_up(db_bytes) + store_mb(db_bytes)


GUEST_HOST_SHARE = 2             # потолок гостя — не выше 1/2 памяти хоста (служба хоста при записи юнита)


def meminfo_total_mb(text: str) -> int:
    """Память хоста (MemTotal) из текста /proc/meminfo, МБ; не разобрать — 0."""
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return 0


def guest_memory_cap_mb(memory_mb: int, host_mb: int) -> int:
    """Потолок памяти гостя, урезанный сверху долей памяти хоста (`GUEST_HOST_SHARE`), но не
    ниже `GUEST_MEM_FLOOR_MB` (ниже скрипт зоны не ставит). Размеры, из которых его считают,
    берутся и с диска гостя — сам он свой потолок за этот верх не поднимет. Память хоста не
    известна (0) или потолок не назван (0 — умолчание скрипта) — как есть."""
    if host_mb <= 0 or memory_mb <= 0:
        return int(memory_mb)
    return min(int(memory_mb), max(GUEST_MEM_FLOOR_MB, int(host_mb) // GUEST_HOST_SHARE))


def guest_memory_mb(db_bytes: int) -> int:
    """Потолок памяти гостя (MemoryMax юнита, GUEST_MEMORY_MB скрипта): `guest_need_mb` с
    четвертью, не меньше GUEST_MEM_FLOOR_MB. MemoryHigh скрипт ставит в 4/5 потолка — не ниже
    веса: выше него ядро тормозит процесс, а до убийства остаётся четверть на всплеск."""
    return max(GUEST_MEM_FLOOR_MB, -(-guest_need_mb(db_bytes) * 5 // 4))
