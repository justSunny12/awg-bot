"""store.py — хранилище модуля users: строки профилей.

Строка профиля здесь — только таблица `clients`. Подписка и квота профиля,
которые заводятся вместе с ней, — таблицы своих модулей: их строки этот модуль
не пишет, а просит завести (порт `Profiles` в `ops.py`).

Маска причин блокировки меняется одним `UPDATE` с побитовой операцией: чтение,
правка и запись из двух потоков теряли бы бит, поставленный между ними.

Выборки прежнего слоя базы (`awgbot/infra/db`) — тоже здесь, тем же текстом: профиль
одной строкой с его сроком, квотой, отсрочкой и приостановкой, с аккаунтом основной
привязки участника. Чужие таблицы они только читают (реестр владения
называет модуль в `reads`); пишет их каждый владелец своим хранилищем.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final, Mapping, Sequence

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

_COLS: Final = ("id, name, kind, is_service, activation_status, participant_id, device_limit, block_reason, "
                "routing_allowed, created_at")

# Профиль с его Telegram-аккаунтом. Аккаунт, имя и короткое имя человека живут у привязок
# участника профиля (идентичность агента); прежнему слою они нужны полями профиля — здесь
# они выводятся из ОСНОВНОЙ привязки `telegram` участника (старейшей: её же несёт провод
# пары и зеркало администратора в окружении). Подзапрос ставится на место таблицы `clients`
# везде, где запросу нужен `tg_id`: условия и сортировки по нему остаются как были.
# Тот же текст стоит в хранилище устройств (держатель и владелец устройства) — сверяет тест.
CLIENTS_V: Final = """(SELECT cl.*, CAST(ti.subject AS INTEGER) AS tg_id, COALESCE(ti.label, '') AS tg_name,
        ti.seen_at AS tg_name_at, COALESCE(ti.handle, '') AS tg_username
 FROM clients cl
 LEFT JOIN identities ti ON ti.id = (SELECT MIN(x.id) FROM identities x
                                     WHERE x.participant_id = cl.participant_id AND x.provider = 'telegram'))"""

# JOIN-выборки: собирают нормализованные таблицы в одну строку для builder'ов.
# Подписка и квота — INNER (всегда есть); grace/pause/friend — LEFT (ленивые).
CLIENT_SELECT: Final = """
SELECT c.*, s.period_start, s.period_end, s.period_kind, s.status, s.notified_thresholds,
       q.traffic_limit, q.bonus_bytes, q.bonus_granted_month, q.traffic_notified,
       g.grace_used, g.grace_pending_cut,
       p.pause_active_since, p.pause_reserved_days, p.pause_used_days,
       p.pause_balance_days, p.pause_mode, p.pause_saved_end, p.resume_code
FROM """ + CLIENTS_V + """ c
JOIN client_subscription s ON s.client_id = c.id
JOIN client_quota q        ON q.client_id = c.id
LEFT JOIN client_grace g   ON g.client_id = c.id
LEFT JOIN client_pause p   ON p.client_id = c.id
"""

# истории профиля, которые чистит срок хранения
_HISTORIES: Final = frozenset({"clients_histories"})

Row = sqlite3.Row


def profiles_besides_tg(con: sqlite3.Connection, account: int) -> int:
    """Профили (кроме служебного), не привязанные к этому аккаунту, — в базе соединения `con`
    (копия, снимок, база рядом)."""
    return int(con.execute(f"SELECT COUNT(*) FROM {CLIENTS_V} c WHERE c.is_service = 0 "
                           "AND (c.tg_id IS NULL OR c.tg_id != ?)", (account,)).fetchone()[0])


def client_tgs(con: sqlite3.Connection) -> dict[int, tuple[object, object]]:
    """{id профиля: (аккаунт или None, имя профиля)} — все профили базы соединения `con`."""
    return {int(r[0]): (r[1], r[2]) for r in con.execute(f"SELECT c.id, c.tg_id, c.name FROM {CLIENTS_V} c")}


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── чтение ───────────────────────────────────────────────────────────────

    def get(self, profile: int) -> Row | None:
        row: Row | None = self._q(f"SELECT {_COLS} FROM clients WHERE id = ?", (profile,)).fetchone()
        return row

    def page(self, after: int, limit: int) -> list[Row]:
        """Профили без служебного, по возрастанию номера, начиная за `after`."""
        return list(self._q(f"SELECT {_COLS} FROM clients WHERE is_service = 0 AND id > ? ORDER BY id LIMIT ?",
                            (after, limit)))

    def of_participant(self, participant: int) -> Row | None:
        """Профиль участника (у участника он один); служебный ничей."""
        row: Row | None = self._q(f"SELECT {_COLS} FROM clients WHERE participant_id = ? AND is_service = 0",
                                  (participant,)).fetchone()
        return row

    def service(self) -> int | None:
        row = self._q("SELECT id FROM clients WHERE is_service = 1 ORDER BY id LIMIT 1").fetchone()
        return None if row is None else int(row["id"])

    # ── запись ───────────────────────────────────────────────────────────────

    def insert(self, name: str, device_limit: int, at: str, *, kind: str = "owner", state: str = "pending") -> int:
        """Строка профиля без участника; подписку и квоту к ней заводит вызывающий."""
        cur = self._q("INSERT INTO clients (name, device_limit, activation_status, is_service, created_at, kind) "
                      "VALUES (?, ?, ?, 0, ?, ?)", (name, device_limit, state, at, kind))
        return int(cur.lastrowid or 0)

    def participant_put(self, profile: int, participant: int | None) -> None:
        self._q("UPDATE clients SET participant_id = ? WHERE id = ?", (participant, profile))

    def activate(self, profile: int, participant: int) -> None:
        """Профиль получает участника и становится активным — одной записью."""
        self._q("UPDATE clients SET participant_id = ?, activation_status = 'active' WHERE id = ?",
                (participant, profile))

    def state_put(self, profile: int, state: str) -> None:
        self._q("UPDATE clients SET activation_status = ? WHERE id = ?", (state, profile))

    def name_put(self, profile: int, name: str) -> None:
        self._q("UPDATE clients SET name = ? WHERE id = ?", (name, profile))

    def limit_put(self, profile: int, device_limit: int) -> None:
        self._q("UPDATE clients SET device_limit = ? WHERE id = ?", (device_limit, profile))

    def mask(self, profile: int, or_bits: int, and_bits: int) -> int | None:
        """Маска = (маска | or_bits) & and_bits; ответ — маска после записи, `None` — профиля нет."""
        with self._db.tx() as cur:
            cur.execute("UPDATE clients SET block_reason = (block_reason | ?) & ? WHERE id = ?",
                        (or_bits, and_bits, profile))
            row = cur.execute("SELECT block_reason FROM clients WHERE id = ?", (profile,)).fetchone()
        return None if row is None else int(row["block_reason"])

    # ── прежний слой базы: профиль одной строкой ─────────────────────────────
    # Записи ниже зовутся в транзакции вызывающего (слой базы её открыл): своей у них нет.

    def client(self, profile: int) -> Row | None:
        row: Row | None = self._q(CLIENT_SELECT + " WHERE c.id = ?", (profile,)).fetchone()
        return row

    def client_by_tg(self, account: int) -> Row | None:
        row: Row | None = self._q(CLIENT_SELECT + " WHERE c.tg_id = ?", (account,)).fetchone()
        return row

    def client_by_invite(self, code_sha: str) -> Row | None:
        """Профиль, ждущий активации, по хэшу живого кода приглашения."""
        row: Row | None = self._q(
            CLIENT_SELECT + " WHERE c.id = (SELECT k.target_id FROM claims k WHERE k.code_sha256 = ? "
            "AND k.purpose = 'profile') AND c.activation_status = 'pending'",
            (code_sha,)).fetchone()
        return row

    def clients(self, *, include_service: bool, exclude_tg: int | None, admin_first_tg: int | None,
                paused_only: bool, active_finite_only: bool, include_guests: bool) -> list[Row]:
        q = CLIENT_SELECT + " WHERE 1=1"
        params: list[object] = []
        if not include_service:
            q += " AND c.is_service = 0"
        if not include_guests:
            q += " AND c.kind = 'owner'"
        if paused_only:
            q += " AND p.pause_active_since IS NOT NULL"
        if active_finite_only:
            # активированные с конечным периодом — кандидаты проверки сроков;
            # бессрочные и неактивированные в Python отсеивались после полного JOIN
            q += " AND c.activation_status = 'active' AND s.period_end IS NOT NULL"
        if exclude_tg is not None:
            q += " AND (c.tg_id IS NULL OR c.tg_id != ?)"
            params.append(exclude_tg)
        # admin_first_tg: профиль администратора всегда идёт первым в списке.
        if admin_first_tg is not None:
            q += " ORDER BY (c.tg_id = ?) DESC, c.is_service DESC, c.name COLLATE NOCASE"
            params.append(admin_first_tg)
        else:
            q += " ORDER BY c.is_service DESC, c.name COLLATE NOCASE"
        return self._db.conn().execute(q, params).fetchall()

    def needing_tg_name(self, older_than_iso: str) -> list[Row]:
        return self._q(
            CLIENT_SELECT + " WHERE c.tg_id IS NOT NULL AND c.is_service = 0 "
            "AND (c.tg_name = '' OR c.tg_name_at IS NULL OR c.tg_name_at < ?) "
            "ORDER BY c.id", (older_than_iso,)).fetchall()

    def participant_row(self, profile: int) -> Row | None:
        """Строка с участником профиля; `None` — профиля нет."""
        row: Row | None = self._q("SELECT participant_id FROM clients WHERE id = ?", (profile,)).fetchone()
        return row

    def participant_used(self, participant: int) -> bool:
        """Участник держит хоть один профиль."""
        return self._q("SELECT 1 FROM clients WHERE participant_id = ?", (participant,)).fetchone() is not None

    def participant_profile(self, participant: int) -> Row | None:
        """Номер, вид и имя профиля участника (служебный — ничей)."""
        row: Row | None = self._q("SELECT id, kind, name FROM clients WHERE participant_id = ? AND is_service = 0",
                                  (participant,)).fetchone()
        return row

    def main_binding(self, profile: int) -> Row | None:
        """Основная привязка участника профиля: строка с `id` (пусто — аккаунта нет)."""
        row: Row | None = self._q(
            "SELECT MIN(i.id) AS id FROM clients c JOIN identities i ON i.participant_id = c.participant_id "
            "AND i.provider = 'telegram' WHERE c.id = ?", (profile,)).fetchone()
        return row

    def columns_put(self, profile: int, cols: Mapping[str, object]) -> None:
        """Точечная правка колонок строки профиля (имена колонок называет слой базы)."""
        assignments = ", ".join(f"{c} = ?" for c in cols)
        values = list(cols.values()) + [profile]
        self._db.conn().execute(f"UPDATE clients SET {assignments} WHERE id = ?", values)

    def delete(self, profile: int) -> None:
        self._q("DELETE FROM clients WHERE id = ?", (profile,))

    def guest_insert(self, name: str, at: str) -> int:
        """Строка гостевого профиля: без лимита, сразу активна; ответ — её номер."""
        cur = self._q(
            """INSERT INTO clients (name, device_limit, activation_status, is_service, created_at, kind)
               VALUES (?, 0, 'active', 0, ?, 'guest')""",
            (name, at))
        return int(cur.lastrowid or 0)

    def service_row(self) -> Row | None:
        """Служебный профиль: номер и имя (`None` — его ещё нет)."""
        row: Row | None = self._q("SELECT id, name FROM clients WHERE is_service = 1 LIMIT 1").fetchone()
        return row

    def service_insert(self, name: str, at: str) -> int:
        cur = self._q(
            """INSERT INTO clients
                       (name, device_limit, activation_status, is_service, created_at)
                       VALUES (?, 0, 'active', 1, ?)""",
            (name, at),
        )
        return int(cur.lastrowid or 0)

    def service_rename(self, profile: int, name: str, former: str) -> None:
        """Прежнее имя служебного профиля — новым, только если имя ещё прежнее."""
        self._q("UPDATE clients SET name = ? WHERE id = ? AND name = ?", (name, profile, former))

    # ── истории профиля ──────────────────────────────────────────────────────

    def snapshot_row(self, profile: int) -> Row | None:
        """Профиль с аккаунтом основной привязки — для снимка перед удалением."""
        row: Row | None = self._q(f"SELECT c.* FROM {CLIENTS_V} c WHERE c.id = ?", (profile,)).fetchone()
        return row

    def history_put(self, row: Row, who: str | None, at: str, reason: str) -> None:
        """Снимок профиля в историю; `who` — привязка словом (`провайдер:номер`) или `None`."""
        self._q(
            """INSERT INTO clients_histories
               (client_id, who, name, device_limit, block_reason, is_service,
                created_at, archived_at, close_reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (row["id"], who, row["name"], row["device_limit"],
             row["block_reason"], row["is_service"], row["created_at"],
             at, reason))

    def history_purge(self, table: str, cutoff_iso: str, batch_size: int) -> int:
        """Пачка записей истории старше `cutoff_iso` — прочь; ответ — сколько снято."""
        if table not in _HISTORIES:
            raise ValueError(f"история {table!r} — не этого модуля")
        return int(self._q(f"DELETE FROM {table} WHERE rowid IN ("
                           f"  SELECT rowid FROM {table} WHERE archived_at < ? LIMIT ?)",
                           (cutoff_iso, batch_size)).rowcount)

    # ── адресаты объявлений ──────────────────────────────────────────────────

    def friends_beyond(self, profiles: Sequence[int], exclude_tg_id: int) -> bool:
        """Среди держателей устройств этих профилей есть аккаунт, кроме `exclude_tg_id`."""
        ph = ",".join("?" * len(profiles))
        row = self._q(
            f"SELECT h.tg_id FROM devices d JOIN {CLIENTS_V} h ON h.id = d.holder_client_id "
            f" WHERE d.client_id IN ({ph}) AND h.tg_id IS NOT NULL AND h.tg_id != ? "
            f" LIMIT 1", (*profiles, exclude_tg_id)).fetchone()
        return row is not None

    def recipients(self, profiles: Sequence[int], owners_only: bool) -> list[Row]:
        """Аккаунты владельцев этих профилей и (кроме `owners_only`) держателей их устройств."""
        ph = ",".join("?" * len(profiles))
        q = (f"SELECT c.tg_id FROM {CLIENTS_V} c "
             f" WHERE c.id IN ({ph}) AND c.tg_id IS NOT NULL AND c.is_service = 0 ")
        params: list[object] = list(profiles)
        if not owners_only:          # объявление с продлением — только владельцам
            q += (f"UNION "
                  f"SELECT h.tg_id FROM devices d JOIN {CLIENTS_V} h ON h.id = d.holder_client_id "
                  f" WHERE d.client_id IN ({ph}) AND h.tg_id IS NOT NULL")
            params += list(profiles)
        return self._db.conn().execute(q, params).fetchall()

    def audience(self, profiles: Sequence[int], owners_only: bool) -> list[Row]:
        """(участник, профиль) владельцев этих профилей и, кроме `owners_only`, (участник, NULL)
        держателей их устройств — строка на каждую связь; служебный профиль и профиль без
        участника не в счёт. Кто из них с каким адресом, решает вызывающий по привязкам."""
        ph = ",".join("?" * len(profiles))
        q = (f"SELECT c.participant_id AS participant, c.id AS profile FROM clients c "
             f" WHERE c.id IN ({ph}) AND c.participant_id IS NOT NULL AND c.is_service = 0 ")
        params: list[object] = list(profiles)
        if not owners_only:
            q += ("UNION ALL "
                  f"SELECT h.participant_id AS participant, NULL AS profile FROM devices d "
                  f" JOIN clients h ON h.id = d.holder_client_id "
                  f" WHERE d.client_id IN ({ph}) AND h.participant_id IS NOT NULL")
            params += list(profiles)
        return self._db.conn().execute(q, params).fetchall()
