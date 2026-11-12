"""store.py — хранилище модуля devices: записи устройств и их истории.

Строка устройства здесь — только таблица `devices`; строка его счётчиков
(`device_traffic`) — таблица модуля трафика: этот модуль её не пишет, а просит
завести вместе с записью (порт `Rows` в `ops.py`).

Видимость пары переезда. В окне переезда у устройства две записи на двух
интерфейсах; человеку показывается одна. Идёт переезд — видна НОВАЯ запись
пары; не идёт — СТАРАЯ (так выглядит состояние после отмены: двойники живы,
выдаются старые конфиги). Висячая ссылка двойника (старую запись убрала
сверка) читается как «пары нет»: иначе двойник пропал бы из всех списков, а
пир его работал бы.

Маска причин блокировки меняется одним `UPDATE` с побитовой операцией: чтение,
правка и запись из двух потоков теряли бы бит, поставленный между ними.

Выборки прежнего слоя базы (`awgbot/infra/db`) об устройствах — запись одной строкой с
её счётчиками, слотом шлюза, ожидающим кодом передачи, держателем и владельцем, списки
субъекта маршрутизации, устройства вне слотов шлюзов — здесь же, тем же текстом; чужие
таблицы они только читают (реестр владения называет модуль в `reads`).
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final, Iterable, Mapping

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

_COLS: Final = ("d.id, d.client_id, d.name, d.private_key, d.public_key, d.preshared_key, d.address, "
                "d.block_reason, d.routing_on, d.iface, d.twin_of, d.created_at, d.holder_client_id")
# идёт переезд: старая запись пары не видна
_NEW_ONLY: Final = "d.id NOT IN (SELECT twin_of FROM devices WHERE twin_of IS NOT NULL)"
# не идёт: не виден двойник живой старой записи
_OLD_ONLY: Final = "(d.twin_of IS NULL OR NOT EXISTS (SELECT 1 FROM devices o WHERE o.id = d.twin_of))"
# колонки, которые прежний слой правит точечно
FIELDS: Final = frozenset({"name", "private_key", "block_reason", "client_id", "routing_on", "holder_client_id",
                           "iface", "twin_of", "public_key", "preshared_key", "address"})

# истории модуля, которые чистит срок хранения
_HISTORIES: Final = frozenset({"device_friend_histories", "devices_histories"})

# Профиль с аккаунтом основной привязки участника — тот же текст, что у хранилища
# профилей (`CLIENTS_V`; сверяет тест): держатель и владелец устройства.
_PROFILE_V: Final = """(SELECT cl.*, CAST(ti.subject AS INTEGER) AS tg_id, COALESCE(ti.label, '') AS tg_name,
        ti.seen_at AS tg_name_at, COALESCE(ti.handle, '') AS tg_username
 FROM clients cl
 LEFT JOIN identities ti ON ti.id = (SELECT MIN(x.id) FROM identities x
                                     WHERE x.participant_id = cl.participant_id AND x.provider = 'telegram'))"""

# Запись одной строкой для builder'ов прежнего слоя: счётчики — INNER (строка есть всегда),
# держатель, владелец и ожидающий код передачи — LEFT.
DEVICE_SELECT: Final = """
SELECT d.*,
       EXISTS (SELECT 1 FROM gateways g
               WHERE g.device_id = d.id
                  OR (d.twin_of IS NOT NULL AND g.device_id = d.twin_of)) AS is_gateway_eff,
       t.traffic_limit, t.traffic_rx_month, t.traffic_tx_month,
       t.traffic_rx_period, t.traffic_tx_period, t.last_handshake, t.missing_count,
       t.rf_rx_month, t.rf_tx_month,
       CASE WHEN EXISTS (SELECT 1 FROM claims k WHERE k.purpose = 'holder' AND k.target_id = d.id)
            THEN 'pending' END AS friend_status,
       h.tg_id AS holder_tg_id, h.name AS holder_name, h.tg_name AS holder_tg_name,
       h.tg_username AS holder_tg_username,
       oc.tg_id AS owner_tg_id, oc.name AS owner_name, oc.tg_name AS owner_tg_name,
       oc.tg_username AS owner_tg_username
FROM devices d
JOIN device_traffic t     ON t.device_id = d.id
LEFT JOIN """ + _PROFILE_V + """ h  ON h.id = d.holder_client_id
LEFT JOIN """ + _PROFILE_V + """ oc ON oc.id = d.client_id
"""

# Устройства СУБЪЕКТА маршрутизации: свои, которые
# никому не переданы, плюс чужие, которые он держит.
_SUBJECT_WHERE: Final = ("((d.client_id = ? AND d.holder_client_id IS NULL) "
                         "OR d.holder_client_id = ?)")
# Устройство-шлюз (и его двойник в окне переезда) в РФ-доступе не участвует:
# его российский трафик на ВПС вернулся бы по линку на тот же шлюз. Ни в
# списке переключателей, ни в счётчиках «включено на N из M», ни в наборе
# маркировки — а не только «снято при назначении»: флаг мог остаться от
# прежней версии, где шлюз в списке был (и первым).
_NOT_GATEWAY: Final = ("NOT EXISTS (SELECT 1 FROM gateways g WHERE g.device_id = d.id "
                       "OR (d.twin_of IS NOT NULL AND g.device_id = d.twin_of))")
# то же условие для учёта трафика: устройства профиля и учёта РФ — кроме слотов шлюзов и их двойников
_NOT_GATEWAY_SQL: Final = """NOT EXISTS
                 (SELECT 1 FROM gateways g WHERE g.device_id = d.id
                     OR (d.twin_of IS NOT NULL AND g.device_id = d.twin_of))"""

Row = sqlite3.Row


def _visible(running: bool) -> str:
    return _NEW_ONLY if running else _OLD_ONLY


def _slots(n: int) -> str:
    return ", ".join("?" for _ in range(n))


def _admin_is(alias: str, admin_tg_id: int, admin_profile: int | None) -> tuple[str, int]:
    """Условие «профиль `alias` — администратора» и его значение."""
    if admin_profile is not None:
        return f"{alias}.id = ?", int(admin_profile)
    return f"{alias}.tg_id = ?", admin_tg_id


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _q(self, sql: str, args: Iterable[object] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, tuple(args))

    # ── чтение ───────────────────────────────────────────────────────────────

    def get(self, device: int) -> Row | None:
        row: Row | None = self._q(f"SELECT {_COLS} FROM devices d WHERE d.id = ?", (device,)).fetchone()
        return row

    def twin(self, device: int) -> Row | None:
        """Двойник переезда старой записи `device`."""
        row: Row | None = self._q(f"SELECT {_COLS} FROM devices d WHERE d.twin_of = ?", (device,)).fetchone()
        return row

    def page(self, profile: int, running: bool, after: int, limit: int) -> list[Row]:
        """Записи владельца по одной на устройство, по возрастанию номера, начиная за `after`."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.client_id = ? AND {_visible(running)} "
                            "AND d.id > ? ORDER BY d.id LIMIT ?", (profile, after, limit)))

    def held(self, holder: int, running: bool) -> list[Row]:
        """Переданные профилю-держателю — по одной записи на устройство, в порядке передачи."""
        return list(self._q(f"SELECT {_COLS} FROM devices d WHERE d.holder_client_id = ? AND {_visible(running)} "
                            "ORDER BY d.created_at, d.id", (holder,)))

    def count(self, profile: int, running: bool) -> int:
        """Записей владельца по одной на устройство — `COUNT`, без сборки строк."""
        row = self._q(f"SELECT COUNT(*) AS n FROM devices d WHERE d.client_id = ? AND {_visible(running)}",
                      (profile,)).fetchone()
        return int(row["n"])

    def all(self) -> list[Row]:
        """Все записи, двойники тоже."""
        return list(self._q(f"SELECT {_COLS} FROM devices d ORDER BY d.id"))

    def addresses(self) -> set[str]:
        return {str(r["address"]) for r in self._q("SELECT address FROM devices")}

    def blocked_addresses(self) -> list[str]:
        """Адреса записей с любой причиной блокировки."""
        return [str(r["address"]) for r in self._q("SELECT address FROM devices WHERE block_reason != 0")]

    def twins(self) -> dict[int, int]:
        """Старая запись → её двойник, одним запросом."""
        return {int(r["twin_of"]): int(r["id"]) for r in
                self._q("SELECT id, twin_of FROM devices WHERE twin_of IS NOT NULL")}

    def ifaces(self) -> list[str]:
        """Сырые значения интерфейса записей (пустое — интерфейс по умолчанию)."""
        return [str(r["iface"]) for r in self._q("SELECT DISTINCT iface FROM devices ORDER BY iface")]

    def names_by_address(self, addresses: list[str]) -> dict[str, str]:
        if not addresses:
            return {}
        rows = self._q(f"SELECT address, name FROM devices WHERE address IN ({_slots(len(addresses))})", addresses)
        return {str(r["address"]): str(r["name"] or "") for r in rows}

    def archived_names_by_address(self, addresses: list[str]) -> dict[str, str]:
        """Последнее имя удалённого устройства на адрес (запись истории без имени — мимо)."""
        if not addresses:
            return {}
        rows = self._q(f"SELECT address, name FROM devices_histories WHERE address IN ({_slots(len(addresses))}) "
                       "ORDER BY archived_at, id", addresses)
        return {str(r["address"]): str(r["name"] or "") for r in rows if r["name"]}

    # ── запись ───────────────────────────────────────────────────────────────

    def insert(self, client_id: int, name: str, private_key: str | None, public_key: str, preshared_key: str,
               address: str, block_reason: int, iface: str, twin_of: int | None, at: str) -> int:
        """Запись устройства; строку его счётчиков заводит вызывающий той же транзакцией."""
        cur = self._q("INSERT INTO devices (client_id, name, private_key, public_key, preshared_key, address, "
                      "block_reason, iface, twin_of, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (client_id, name, private_key, public_key, preshared_key, address, block_reason, iface,
                       twin_of, at))
        return int(cur.lastrowid or 0)

    def delete(self, device: int) -> None:
        self._q("DELETE FROM devices WHERE id = ?", (device,))

    def put(self, device: int, cols: Mapping[str, object]) -> None:
        """Точечная правка колонок записи (имена — из `FIELDS`)."""
        bad = set(cols) - FIELDS
        if bad:
            raise ValueError(f"devices: неизвестные колонки {sorted(bad)}")
        if cols:
            sets = ", ".join(f"{c} = ?" for c in cols)
            self._q(f"UPDATE devices SET {sets} WHERE id = ?", (*cols.values(), device))

    def mask(self, device: int, or_bits: int, and_bits: int) -> int | None:
        """Маска = (маска | or_bits) & and_bits; ответ — маска после записи, `None` — записи нет."""
        with self._db.tx() as cur:
            cur.execute("UPDATE devices SET block_reason = (block_reason | ?) & ? WHERE id = ?",
                        (or_bits, and_bits, device))
            row = cur.execute("SELECT block_reason FROM devices WHERE id = ?", (device,)).fetchone()
        return None if row is None else int(row["block_reason"])

    def iface_normalize(self, default: str) -> int:
        """Явное имя интерфейса по умолчанию — пустой строкой; ответ — сколько записей правлено."""
        return int(self._q("UPDATE devices SET iface = '' WHERE iface = ?", (default,)).rowcount)

    # ── истории ──────────────────────────────────────────────────────────────

    def archive(self, row: Row, traffic_limit: int | None, at: str, reason: str) -> None:
        """Снимок записи перед удалением; предел трафика — на момент снимка (его даёт вызывающий)."""
        self._q("INSERT INTO devices_histories (device_id, client_id, name, public_key, address, block_reason, "
                "traffic_limit, created_at, archived_at, close_reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["id"], row["client_id"], row["name"], row["public_key"], row["address"], row["block_reason"],
                 traffic_limit, row["created_at"], at, reason))

    def archive_row(self, device: int) -> Row | None:
        """Запись с пределом трафика (`t_limit`) — для снимка перед удалением."""
        row: Row | None = self._q(
            "SELECT d.*, t.traffic_limit AS t_limit FROM devices d "
            "JOIN device_traffic t ON t.device_id = d.id WHERE d.id = ?",
            (device,)).fetchone()
        return row

    def friend_owner(self, device: int) -> Row | None:
        """Владелец записи и аккаунт её держателя (`holder_tg`) — для эпизода передачи."""
        row: Row | None = self._q(
            "SELECT d.client_id, h.tg_id AS holder_tg FROM devices d "
            f"LEFT JOIN {_PROFILE_V} h ON h.id = d.holder_client_id WHERE d.id = ?",
            (device,)).fetchone()
        return row

    def friend_history_put(self, device: int, profile: int | None, who: str | None, status: str, at: str,
                           reason: str) -> None:
        """Эпизод передачи — в историю (состояние кода передачи словом: `pending` или `active`)."""
        self._q(
            """INSERT INTO device_friend_histories
               (device_id, client_id, who, friend_status, archived_at, close_reason)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (device, profile, who, status, at, reason))

    def history_purge(self, table: str, cutoff_iso: str, batch_size: int) -> int:
        """Пачка записей истории старше `cutoff_iso` — прочь; ответ — сколько снято."""
        if table not in _HISTORIES:
            raise ValueError(f"история {table!r} — не этого модуля")
        return int(self._q(f"DELETE FROM {table} WHERE rowid IN ("
                           f"  SELECT rowid FROM {table} WHERE archived_at < ? LIMIT ?)",
                           (cutoff_iso, batch_size)).rowcount)

    # ── прежний слой базы: запись одной строкой ──────────────────────────────
    # `running` — идёт переезд (видна новая запись пары), `None` — все записи.

    def row_of(self, device: int) -> Row | None:
        found: Row | None = self._q(DEVICE_SELECT + " WHERE d.id = ?", (device,)).fetchone()
        return found

    def row_by_friend_code(self, code_sha: str) -> Row | None:
        """Запись по хэшу живого кода передачи."""
        found: Row | None = self._q(
            DEVICE_SELECT + " WHERE d.id = (SELECT k.target_id FROM claims k WHERE k.code_sha256 = ? "
            "AND k.purpose = 'holder')", (code_sha,)).fetchone()
        return found

    def row_twin(self, device: int) -> Row | None:
        found: Row | None = self._q(DEVICE_SELECT + " WHERE d.twin_of = ?", (device,)).fetchone()
        return found

    def row_by_pubkey(self, public_key: str) -> Row | None:
        found: Row | None = self._q(DEVICE_SELECT + " WHERE d.public_key = ?", (public_key,)).fetchone()
        return found

    def rows_held(self, holder: int, running: bool) -> list[Row]:
        return self._q(
            DEVICE_SELECT + " WHERE d.holder_client_id = ?"
            f" AND {_visible(running)} ORDER BY d.created_at, d.id",
            (holder,)).fetchall()

    def rows_lent(self, profile: int, running: bool) -> list[Row]:
        """Свои записи профиля, переданные другим."""
        return self._q(
            DEVICE_SELECT + " WHERE d.client_id = ? AND d.holder_client_id IS NOT NULL "
            f"AND {_visible(running)} ORDER BY d.created_at, d.id",
            (profile,)).fetchall()

    def rows_of(self, profile: int, running: bool | None) -> list[Row]:
        where = "WHERE d.client_id = ?" if running is None else f"WHERE d.client_id = ? AND {_visible(running)}"
        return self._q(DEVICE_SELECT + f" {where} ORDER BY is_gateway_eff DESC, d.created_at",
                       (profile,)).fetchall()

    def rows_all(self) -> list[Row]:
        return self._db.conn().execute(DEVICE_SELECT).fetchall()

    def rows_pending_twins(self) -> list[Row]:
        """Двойники переезда без единого рукопожатия."""
        return self._db.conn().execute(
            DEVICE_SELECT + " WHERE d.twin_of IS NOT NULL "
            "AND (t.last_handshake IS NULL OR t.last_handshake = 0)").fetchall()

    def holds(self, profile: int) -> bool:
        """Профилю передавали хоть одно устройство."""
        return self._q("SELECT 1 FROM devices WHERE holder_client_id = ? LIMIT 1", (profile,)).fetchone() is not None

    def ids_of(self, profile: int) -> list[int]:
        """Номера записей владельца, двойники тоже."""
        return [int(r["id"]) for r in self._q("SELECT id FROM devices WHERE client_id = ?", (profile,)).fetchall()]

    def admin_addresses(self, admin_tg_id: int) -> list[str]:
        """Адреса записей, чей владелец — профиль администратора по номеру аккаунта (служебный — мимо)."""
        rows = self._q(
            "SELECT d.address FROM devices d "
            f"JOIN {_PROFILE_V} c ON c.id = d.client_id "
            "WHERE c.tg_id = ? AND c.is_service = 0", (admin_tg_id,)).fetchall()
        return [r["address"] for r in rows]

    def twin_dups(self) -> list[Row]:
        """Записи-двойники исходных записей, у которых двойников больше одного."""
        return self._db.conn().execute(
            "SELECT id, twin_of FROM devices WHERE twin_of IS NOT NULL AND twin_of IN "
            "(SELECT twin_of FROM devices WHERE twin_of IS NOT NULL GROUP BY twin_of HAVING COUNT(*) > 1) "
            "ORDER BY twin_of, id").fetchall()

    def keys_row(self, device: int) -> Row | None:
        """Открытый и закрытый ключ записи."""
        found: Row | None = self._q("SELECT public_key, private_key FROM devices WHERE id = ?", (device,)).fetchone()
        return found

    def private_key_restore(self, public_key: str, private_key: str) -> int:
        """Закрытый ключ — записи без ключа с этим открытым; ответ — сколько записей правлено."""
        return int(self._q("UPDATE devices SET private_key = ? WHERE public_key = ? AND "
                           "(private_key IS NULL OR private_key = '')", (private_key, public_key)).rowcount)

    # ── прежний слой базы: вне слотов шлюзов ─────────────────────────────────

    def ids_not_gateway(self, profile: int) -> list[int]:
        """Записи профиля (обе записи пары), кроме слотов шлюзов и их двойников."""
        return [int(r["id"]) for r in self._q(
            f"SELECT d.id FROM devices d WHERE d.client_id = ? AND {_NOT_GATEWAY_SQL}", (profile,))]

    def rf_acct(self) -> list[tuple[int, str]]:
        """[(запись, адрес)] — все записи, кроме слотов шлюзов и их двойников."""
        return [(int(r["id"]), str(r["address"] or "")) for r in self._q(
            f"SELECT d.id, d.address FROM devices d WHERE {_NOT_GATEWAY_SQL} ORDER BY d.id")]

    def owners_not_gateway(self) -> dict[int, int]:
        """Запись → её владелец, кроме слотов шлюзов и их двойников."""
        return {int(r["id"]): int(r["client_id"]) for r in self._q(
            f"SELECT d.id, d.client_id FROM devices d WHERE {_NOT_GATEWAY_SQL}")}

    # ── прежний слой базы: маршрутизация ─────────────────────────────────────

    def routing_allowed(self, admin_tg_id: int, admin_profile: int | None) -> list[Row]:
        """Профили с разрешённым РФ-доступом и держатели устройств от разрешённых владельцев."""
        own, arg = _admin_is("c", admin_tg_id, admin_profile)
        donor, _ = _admin_is("oc", admin_tg_id, admin_profile)
        return self._q(
            f"SELECT c.id AS id FROM {_PROFILE_V} c "
            f" WHERE c.is_service = 0 AND (c.routing_allowed = 1 OR {own}) "
            "UNION "
            # держатели чужих устройств от разрешённого владельца — свой набор
            # у каждого субъекта
            "SELECT DISTINCT d.holder_client_id FROM devices d "
            f"  JOIN {_PROFILE_V} oc ON oc.id = d.client_id "
            " WHERE d.holder_client_id IS NOT NULL "
            f"   AND (oc.routing_allowed = 1 OR {donor})",
            (arg, arg)).fetchall()

    def routing_active(self, admin_tg_id: int, admin_profile: int | None) -> list[Row]:
        """(субъект, адрес) записей с включённым режимом поверх разрешения владельца, кроме шлюзов."""
        # Субъект — ДЕРЖАТЕЛЬ: переданное устройство идёт
        # в набор того, кто им управляет; разрешение — владельца устройства.
        own, arg = _admin_is("c", admin_tg_id, admin_profile)
        return self._q(
            """SELECT COALESCE(d.holder_client_id, d.client_id) AS subject, d.address
                     FROM devices d
                     JOIN """ + _PROFILE_V + """ c ON c.id = d.client_id
                    WHERE d.routing_on = 1
                      AND (c.routing_allowed = 1 OR """ + own + """)
                      AND """ + _NOT_GATEWAY + """
                    ORDER BY subject, d.address""",
            (arg,)).fetchall()

    @staticmethod
    def _subject_where(admin_tg_id: int, admin_profile: int | None, running: bool) -> tuple[str, int]:
        """Видимые записи субъекта, у которых РФ-доступ РАЗРЕШЁН владельцем (свои — по своему
        разрешению, удерживаемые — по разрешению дарителя); второе — значение условия
        «владелец — администратор»."""
        donor, arg = _admin_is("oc", admin_tg_id, admin_profile)
        elig = (f"EXISTS (SELECT 1 FROM {_PROFILE_V} oc WHERE oc.id = d.client_id "
                f"AND (oc.routing_allowed = 1 OR {donor}))")
        return f"WHERE {_SUBJECT_WHERE} AND {elig} AND {_visible(running)} AND {_NOT_GATEWAY}", arg

    def routing_counts(self, profile: int, admin_tg_id: int, admin_profile: int | None,
                       running: bool) -> tuple[int, int]:
        """(включено, всего) по видимым записям субъекта с разрешённым РФ-доступом."""
        where, arg = self._subject_where(admin_tg_id, admin_profile, running)
        row = self._q(
            f"SELECT COALESCE(SUM(d.routing_on), 0) AS on_, COUNT(*) AS n FROM devices d {where}",
            (profile, profile, arg)).fetchone()
        return int(row["on_"]), int(row["n"])

    def routing_rows(self, profile: int, admin_tg_id: int, admin_profile: int | None, running: bool) -> list[Row]:
        """Записи субъекта для экрана переключателей: свои непереданные, затем удерживаемые."""
        where, arg = self._subject_where(admin_tg_id, admin_profile, running)
        return self._q(
            DEVICE_SELECT + f" {where} "
            "ORDER BY (d.holder_client_id IS NOT NULL), is_gateway_eff DESC, d.created_at",
            (profile, profile, arg)).fetchall()

    def routing_owner_put(self, profile: int, on: bool) -> int:
        """Режим всех записей владельца, включая переданные, кроме шлюзов; ответ — сколько правлено."""
        return int(self._q("UPDATE devices AS d SET routing_on = ? "
                           f" WHERE d.client_id = ? AND routing_on <> ? AND {_NOT_GATEWAY}",
                           (1 if on else 0, profile, 1 if on else 0)).rowcount)
