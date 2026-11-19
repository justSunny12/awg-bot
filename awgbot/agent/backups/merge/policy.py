"""policy.py — правила слияния при возврате пользователей с резерва: у каждой колонки каждой таблицы, чьи
строки слияние сливает по колонкам (`replica.merge = "rows"` реестра владения), есть правило; колонка без
правила — отказ слияния `unruled` с откатом (новая колонка не сольётся молча по чужому правилу).

Три базы: `base` — снимок, с которого резерв начал; `cur` — живая база основы; `rep` — реплика гостя.

- `changed` — значение реплики, если оно отличается от снимка (резерв менял поле), иначе значение основы
  (её изменение после снимка остаётся);
- `mask` — побитно: бит, поставленный или снятый на резерве, — как на резерве; прочие — как у основы;
- `counter` — `cur + (rep − base)`; счётчик на резерве меньше снимка — был сброс месяца: значение
  реплики, а дельта основы `cur − base` уходит в архив прошлого месяца (`traffic_monthly`);
- `max` — большее из двух (момент последнего рукопожатия);
- `cur` — только основы (момент создания, закрытые ключи устройств — в реплику они не едут; признак слота);
- `key` — ключ строки: не сливается.

Служебные поля таблицы: `_key` — ключ строки; `_parent` — (таблица-родитель, колонка): строка без
родителя в основе не вставляется; `_cascade` — что уходит вместе с удалённой строкой; `_place` — место,
которое строка занимает (код — место «цель кода»): место, освобождённое резервом, освобождается и у
основы, даже если она успела положить туда другую строку.

Таблицы без правил по колонкам — из реестра владения (`replica.merge`): `cur` — целиком основы, `rep` —
целиком реплики, `append` — строки реплики дописываются (истории: в снимок они не ехали, всё в реплике —
новое). Состояние — ключи, которые едут гостю (`replica = "in"` ключа), и отметка месячного сброса
трафика (`STATE_CHANGED`): без неё сверка пределов по счётчикам, сброшенным на резерве, молчит.
"""
from __future__ import annotations

from typing import Final, Sequence

from awgbot.proto import owners

CHANGED, MASK, COUNTER, MAX, CUR, REP, KEY = "changed", "mask", "counter", "max", "cur", "rep", "key"

TABLES: Final[dict[str, dict[str, object]]] = {
    # участник — раньше профиля: профиль ссылается на его номер
    "participants": {
        "_key": ("id",), "_cascade": "participant",
        "id": KEY, "name": CHANGED, "created_at": CUR,
    },
    "participant_roles": {
        "_key": ("participant_id", "role"), "_parent": ("participants", "participant_id"),
        "participant_id": KEY, "role": KEY,
    },
    "identities": {
        "_key": ("id",), "_parent": ("participants", "participant_id"),
        "id": KEY, "participant_id": CHANGED, "provider": CHANGED, "subject": CHANGED, "label": CHANGED,
        "handle": CHANGED, "seen_at": CHANGED, "seen_by": CHANGED, "created_at": CUR,
    },
    # цель кода — профиль или устройство (ссылка с условием): без цели в основе код не вставляется
    "claims": {
        "_key": ("code_sha256",), "_place": ("purpose", "target_id"),
        "code_sha256": KEY, "purpose": CHANGED, "target_id": CHANGED, "mode": CHANGED, "expires_at": CHANGED,
        "created_by": CHANGED, "created_at": CUR,
    },
    "clients": {
        "_key": ("id",), "_cascade": "client",
        "id": KEY, "participant_id": CHANGED, "name": CHANGED, "device_limit": CHANGED,
        "activation_status": CHANGED, "is_service": CUR, "created_at": CUR, "kind": CHANGED,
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
    "block_profile": {
        "_key": ("profile_id",), "_parent": ("clients", "profile_id"),
        "profile_id": KEY, "reasons": MASK,
    },
    "routing_grant": {
        "_key": ("profile_id",), "_parent": ("clients", "profile_id"),
        "profile_id": KEY, "granted_at": CHANGED,
    },
    "routing_domain": {
        "_key": ("profile_id", "domain"), "_parent": ("clients", "profile_id"),
        "profile_id": KEY, "domain": KEY, "added_at": CHANGED,
    },
    "devices": {
        "_key": ("id",), "_cascade": "device", "_parent": ("clients", "client_id"),
        "id": KEY, "client_id": CHANGED, "name": CHANGED, "private_key": CUR, "public_key": CHANGED,
        "preshared_key": CHANGED, "address": CHANGED, "iface": CHANGED, "is_gateway": CUR, "twin_of": CHANGED,
        "created_at": CUR, "holder_client_id": CHANGED,
    },
    "block_device": {
        "_key": ("device_id",), "_parent": ("devices", "device_id"),
        "device_id": KEY, "reasons": MASK,
    },
    "routing_device": {
        "_key": ("device_id",), "_parent": ("devices", "device_id"),
        "device_id": KEY, "is_on": CHANGED,
    },
    "device_traffic": {
        "_key": ("device_id",), "_parent": ("devices", "device_id"),
        "device_id": KEY, "traffic_limit": CHANGED, "traffic_rx_month": COUNTER, "traffic_tx_month": COUNTER,
        "traffic_rx_period": COUNTER, "traffic_tx_period": COUNTER, "rf_rx_month": COUNTER, "rf_tx_month": COUNTER,
        "last_handshake": MAX,
    },
    "migration_cohort": {
        "_key": ("device_id",), "_parent": ("devices", "device_id"),
        "device_id": KEY,
        "frozen": CHANGED,                     # в замороженном составе переезда или отметка вне его
        "greeted": MAX,                        # «переехало» сказано — назад не снимается
    },
}

_OWNERS: Final = owners.load()
TABLE_CUR: Final[tuple[str, ...]] = _OWNERS.tables("replica", "cur", "merge")
TABLE_REP: Final[tuple[str, ...]] = _OWNERS.tables("replica", "rep", "merge")
TABLE_APPEND: Final[tuple[str, ...]] = _OWNERS.tables("replica", "append", "merge")
TABLE_ROWS: Final[tuple[str, ...]] = _OWNERS.tables("replica", "rows", "merge")
# ключи состояния, что едут гостю в реплике (`replica = "in"`), — тот же белый список, что у пакета переезда
STATE_KEYS: Final[tuple[str, ...]] = _OWNERS.state_forms(replica="in")
# ключ этого хоста, который реплика всё же несёт: месячный сброс трафика, сделанный на резерве
STATE_CHANGED: Final[tuple[str, ...]] = ("last_monthly_reset",)
# архив месяца при сбросе на резерве: колонки счётчиков → колонки архива
MONTH_ARCHIVE: Final = {"traffic_rx_month": "rx", "traffic_tx_month": "tx", "rf_rx_month": "rf_rx",
                        "rf_tx_month": "rf_tx"}
PARTICIPANT_CHILDREN: Final = ("identities", "participant_roles")


def columns(table: str) -> dict[str, str]:
    return {k: str(v) for k, v in TABLES[table].items() if not k.startswith("_")}


def _names(table: str, field: str) -> tuple[str, ...] | None:
    got = TABLES[table].get(field)
    return tuple(str(x) for x in got) if isinstance(got, tuple) else None


def key_of(table: str) -> tuple[str, ...]:
    return _names(table, "_key") or ()


def parent_of(table: str) -> tuple[str, str] | None:
    got = _names(table, "_parent")
    return (got[0], got[1]) if got is not None else None


def place_of(table: str) -> tuple[str, ...] | None:
    return _names(table, "_place")


def cascade_of(table: str) -> str:
    return str(TABLES.get(table, {}).get("_cascade") or "")


def unruled() -> tuple[str, ...]:
    """Таблицы, которые реестр сливает по колонкам, а правил у них здесь нет."""
    return tuple(t for t in TABLE_ROWS if t not in TABLES)


def order(own_id: Sequence[str]) -> list[str]:
    """Порядок слияния: сначала таблицы со своим номером строки (родитель раньше ссылающегося) — их новые
    номера нужны остальным; затем прочие в порядке правил (родитель раньше ребёнка)."""
    return [t for t in own_id if t in TABLES] + [t for t in TABLES if t not in own_id]


__all__ = ["CHANGED", "COUNTER", "CUR", "KEY", "MASK", "MAX", "MONTH_ARCHIVE", "REP", "STATE_CHANGED", "STATE_KEYS",
           "TABLES", "TABLE_APPEND", "TABLE_CUR", "TABLE_REP", "TABLE_ROWS", "cascade_of", "columns", "key_of",
           "order", "parent_of", "place_of", "unruled"]
