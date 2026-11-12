"""
policy.py — реестр правил слияния при возврате пользователей с резерва: у каждой
колонки каждой таблицы данных пользователей есть правило, новая колонка без
правила роняет сторож-тест (как реестр слотовых ключей).

Правила колонок (три базы: `base` — снимок, с которого резерв начал, `cur` —
живая база основы, `rep` — реплика гостя):

- `changed`  — значение реплики, если оно отличается от снимка (резерв менял
               поле), иначе значение основы (её изменение после снимка остаётся);
- `mask`     — побитно: бит, поставленный или снятый на резерве, — как на
               резерве; прочие — как у основы;
- `counter`  — `cur + (rep − base)`; счётчик на резерве меньше снимка — был
               сброс месяца: значение реплики, а дельта основы `cur − base`
               уходит в архив прошлого месяца (`traffic_monthly`);
- `max`      — большее из двух (время последнего рукопожатия);
- `cur`      — только основы (базы счётчиков ядра её хоста, закрытые ключи
               устройств — в реплику они не едут);
- `rep`      — реплики (меню пользователей);
- `key`      — ключ строки: не сливается.

Служебные поля таблицы: `_key` — ключ строки; `_parent` — (таблица-родитель,
колонка): строка без родителя в основе не вставляется; `_cascade` — что уходит
вместе с удалённой строкой; `_place` — место, которое строка занимает (код —
место «цель кода»): место, освобождённое резервом, освобождается и у основы,
даже если она успела положить туда другую строку.

Общие для пары строки — не все (util/dbnames.ROWS: привязки только Telegram,
коды без кода администратора): местные строки слияние не читает ни в одной из
трёх баз — в реплике их нет, и «нет в реплике» для них не значит «удалено».

Таблицы без правил по колонкам: `TABLE_CUR` — целиком основы (слоты, пара,
базы счётчиков), `TABLE_REP` — целиком реплики, `TABLE_APPEND` — строки
реплики дописываются (история: в снимок она не ехала, всё в реплике — новое),
`TABLE_STATE` — таблицы состояния: только ключи белого списка пакета из реплики.
"""
from __future__ import annotations

from typing import Any

from awgbot.proto import owners

# Общие с журналом пары имена строк (awgbot/util/dbnames.py): ссылки, уникальность, свой id.
# Модуль их не импортирует — значения ставит прежний путь (`awgbot/domain/backup/merge/policy.py`)
# при импорте, как прежде их давал импорт уровня модуля.
OWN_ID: Any = None
REFS: Any = None
UNIQUE: Any = None

CHANGED, MASK, COUNTER, MAX, CUR, REP, KEY = "changed", "mask", "counter", "max", "cur", "rep", "key"

# таблицы данных пользователей: ключ строки → правила колонок
TABLES: dict[str, dict] = {
    # участник — раньше профиля: профиль ссылается на его номер
    "participants": {
        "_key": ("id",), "_cascade": "participant",
        "id": KEY, "name": CHANGED, "created_at": CUR,
    },
    "clients": {
        "_key": ("id",), "_cascade": "client",
        "id": KEY, "participant_id": CHANGED, "name": CHANGED, "device_limit": CHANGED, "block_reason": MASK,
        "activation_status": CHANGED, "is_service": CUR, "created_at": CUR,
        "kind": CHANGED, "routing_allowed": CHANGED,
    },
    "client_subscription": {
        "_key": ("client_id",), "_parent": ("clients", "client_id"),
        "client_id": KEY, "period_start": CHANGED, "period_end": CHANGED, "period_kind": CHANGED, "status": CHANGED,
        "notified_thresholds": CHANGED,
    },
    "client_quota": {
        "_key": ("client_id",), "_parent": ("clients", "client_id"),
        "client_id": KEY, "traffic_limit": CHANGED, "bonus_bytes": CHANGED, "bonus_granted_month": CHANGED,
        "traffic_notified": CHANGED,
    },
    "client_grace": {
        "_key": ("client_id",), "_parent": ("clients", "client_id"),
        "client_id": KEY, "grace_used": CHANGED, "grace_pending_cut": CHANGED,
    },
    "client_pause": {
        "_key": ("client_id",), "_parent": ("clients", "client_id"),
        "client_id": KEY, "pause_active_since": CHANGED, "pause_reserved_days": CHANGED, "pause_used_days": CHANGED,
        "pause_balance_days": CHANGED, "pause_mode": CHANGED, "pause_saved_end": CHANGED, "resume_code": CHANGED,
    },
    "devices": {
        "_key": ("id",), "_cascade": "device", "_parent": ("clients", "client_id"),
        "id": KEY, "client_id": CHANGED, "name": CHANGED, "private_key": CUR, "public_key": CHANGED,
        "preshared_key": CHANGED, "address": CHANGED, "block_reason": MASK, "routing_on": CHANGED, "iface": CHANGED,
        "is_gateway": CUR, "twin_of": CHANGED, "created_at": CUR, "holder_client_id": CHANGED,
    },
    "device_traffic": {
        "_key": ("device_id",), "_parent": ("devices", "device_id"),
        "device_id": KEY, "traffic_limit": CHANGED, "traffic_rx_month": COUNTER, "traffic_tx_month": COUNTER,
        "traffic_rx_period": COUNTER, "traffic_tx_period": COUNTER, "rf_rx_month": COUNTER, "rf_tx_month": COUNTER,
        "last_handshake": MAX, "missing_count": CUR,
    },
    "identities": {
        "_key": ("id",), "_parent": ("participants", "participant_id"),
        "id": KEY, "participant_id": CHANGED, "provider": CHANGED, "subject": CHANGED, "label": CHANGED,
        "handle": CHANGED, "seen_at": CHANGED, "created_at": CUR,
    },
    "participant_roles": {
        "_key": ("participant_id", "role"), "_parent": ("participants", "participant_id"),
        "participant_id": KEY, "role": KEY,
    },
    # цель кода — профиль или устройство (REFS с условием): без цели в основе код не вставляется
    "claims": {
        "_key": ("code_sha256",), "_place": ("purpose", "target_id"),
        "code_sha256": KEY, "purpose": CHANGED, "target_id": CHANGED, "mode": CHANGED, "expires_at": CHANGED,
        "created_by": CHANGED, "created_at": CUR,
    },
    "client_routing_domains": {
        "_key": ("client_id", "domain"), "_parent": ("clients", "client_id"),
        "client_id": KEY, "domain": KEY, "added_at": CHANGED,
    },
    "migration_cohort": {
        "_key": ("device_id",), "_parent": ("devices", "device_id"),
        "device_id": KEY,
    },
}

# таблицы без правил по колонкам — из реестра владения: что слияние берёт у таблицы
# целиком, записано у неё (replica.merge), рядом с владельцем и классом журнала
_OWNERS = owners.load()
TABLE_CUR: tuple[str, ...] = _OWNERS.tables("replica", "cur", "merge")
TABLE_REP: tuple[str, ...] = _OWNERS.tables("replica", "rep", "merge")
TABLE_APPEND: tuple[str, ...] = _OWNERS.tables("replica", "append", "merge")
TABLE_STATE: tuple[str, ...] = tuple(rec.name for rec in _OWNERS.of_kind("state"))

# Уникальные значения, за которые спорят строка резерва и строка, созданная основой после
# снимка (UNIQUE), ссылки на id при переносе строк под новый id (REFS) и таблицы со своим id
# (OWN_ID) — из util/dbnames: те же, что у перебазирования хвоста журнала.
# месячный архив при сбросе месяца на резерве: колонки счётчиков → колонки архива
MONTH_ARCHIVE = {"traffic_rx_month": "rx", "traffic_tx_month": "tx", "rf_rx_month": "rf_rx", "rf_tx_month": "rf_tx"}


def columns(table: str) -> dict[str, str]:
    return {k: v for k, v in TABLES[table].items() if not k.startswith("_")}


def key_of(table: str) -> tuple[str, ...]:
    return tuple(TABLES[table]["_key"])


def order() -> list[str]:
    """Порядок слияния: сначала таблицы со своим id (родитель раньше ссылающегося) —
    их новые номера нужны остальным."""
    return [t for t in OWN_ID if t in TABLES] + [t for t in TABLES if t not in OWN_ID]


def all_tables() -> set[str]:
    return set(TABLES) | set(TABLE_CUR) | set(TABLE_REP) | set(TABLE_APPEND) | set(TABLE_STATE)
