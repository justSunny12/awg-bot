"""
dbnames.py — имена таблиц и колонок базы, нужные нескольким слоям: исторические
таблицы (реестр для дженерик-очистки и для части бота пакета переезда), колонки
данных хоста, которые резерву не едут, и то, что операторы всей базы (журнал
пары, слияние при возврате, реплика пакета) обязаны знать о строках одинаково:
какие строки общие для пары, у каких таблиц свой номер строки, кто на него
ссылается и какие значения уникальны. Нижний слой: схема (infra/db), util/rsvpkg,
util/rsvjrn и слияние берут списки отсюда, чтобы util не зависел от infra.
"""
from __future__ import annotations

from typing import Mapping

from awgbot.proto import owners

# У всех есть столбец archived_at, по которому считается ретеншн и идёт батч-DELETE.
HISTORY_TABLES = [
    "client_pause_histories", "client_grace_histories",
    "client_subscription_histories", "client_quota_histories",
    "device_friend_histories", "client_block_histories",
    "clients_histories", "devices_histories", "device_quota_histories",
    "traffic_monthly", "server_traffic_monthly",
]

# Данные хоста основы, которые резерву не едут ни репликой (rsvpkg/bot `_strip` ставит
# эти значения), ни событиями журнала (rsvjrn/classes не захватывает): локальные сети и
# подписи шлюзов — таблица → {колонка: значение в реплике}.
HOST_TRIMMED: dict[str, dict[str, object]] = {"gateways": {"lan_subnets": "", "label": "", "lan_mode": 0}}

# ── строки, общие для пары ───────────────────────────────────────────────────
# Таблица → {колонка: значения}: общая — строка, у которой каждая названная колонка
# несёт одно из значений (поле rows таблицы в реестре владения). Остальные строки —
# этого хоста: привязка `cli:root`, ключи API, код администратора. Одно условие читают
# все трое — захват и запрет журнала, очистка реплики, слияние: строка, которую один
# счёл общей, а другой местной, либо уехала бы гостю, либо стёрлась бы при возврате
# как «удалённая на резерве».
ROWS: dict[str, Mapping[str, tuple[str, ...]]] = {
    rec.name: dict(rec.rows) for rec in owners.load().of_kind("db") if rec.rows}


def rows_sql(table: str, side: str = "") -> str:
    """Условие общей строки текстом SQL (`side` — `NEW`, `OLD` или имя таблицы впереди
    колонки); пусто — общие все строки. Имена и значения проверены по форме реестром."""
    cond = ROWS.get(table)
    if not cond:
        return ""
    dot = f"{side}." if side else ""
    return " AND ".join(f'{dot}"{col}" IN (' + ", ".join(f"'{v}'" for v in values) + ")"
                        for col, values in cond.items())


def rows_ok(table: str, values: Mapping[str, object] | None, *, partial: bool = False) -> bool:
    """Строка с такими значениями — общая. `partial` — образ неполный (правка несёт
    не все колонки): судить только по колонкам, которые в нём есть."""
    cond = ROWS.get(table)
    if not cond:
        return True
    have = values or {}
    return all((partial and col not in have) or have.get(col) in allowed for col, allowed in cond.items())


# ── номера строк, ссылки, уникальность ───────────────────────────────────────
# Таблицы со своим номером строки (id): строка, заведённая обеими сторонами под одним
# номером, — две разные; при переносе одна получает новый номер, ссылки на неё
# переписываются. Порядок — порядок переноса: родитель раньше того, кто на него ссылается.
OWN_ID: tuple[str, ...] = ("participants", "clients", "devices", "identities")

# Ссылки на номер: родитель → (таблица, колонка, условие). Условие — (колонка, значение)
# той же строки: цель кода — профиль или устройство, смотря чей это код; None — ссылка всегда.
Ref = tuple[str, str, "tuple[str, str] | None"]
REFS: dict[str, tuple[Ref, ...]] = {
    "participants": (("identities", "participant_id", None), ("participant_roles", "participant_id", None),
                     ("clients", "participant_id", None)),
    "clients": (("devices", "client_id", None), ("devices", "holder_client_id", None),
                ("client_subscription", "client_id", None), ("client_quota", "client_id", None),
                ("client_grace", "client_id", None), ("client_pause", "client_id", None),
                ("client_routing_domains", "client_id", None), ("claims", "target_id", ("purpose", "profile"))),
    "devices": (("device_traffic", "device_id", None), ("migration_cohort", "device_id", None),
                ("devices", "twin_of", None), ("claims", "target_id", ("purpose", "holder"))),
}

# Уникальные значения (колонка или несколько вместе), за которые спорят строки двух сторон.
# Последняя колонка набора — та, что называет спор в отчёте (аккаунт, а не поставщик).
UNIQUE: dict[str, tuple[tuple[str, ...], ...]] = {
    "devices": (("address",), ("public_key",)),
    "clients": (("participant_id",),),
    "identities": (("provider", "subject"),),
    "claims": (("purpose", "target_id"),),
}


def refs_from(table: str) -> list[tuple[str, str, "tuple[str, str] | None"]]:
    """Ссылки из строк таблицы: (родитель, колонка, условие)."""
    return [(parent, col, cond) for parent, refs in REFS.items() for t, col, cond in refs if t == table]


def ref_holds(cond: "tuple[str, str] | None", values: Mapping[str, object]) -> bool:
    """Ссылка с условием действует в этой строке."""
    return cond is None or values.get(cond[0]) == cond[1]
