"""store.py — хранилище модуля subscription: срок, отсрочка, приостановка и их истории.

Строка срока (`client_subscription`) есть у каждого профиля; строки отсрочки и
приостановки ленивые: нет строки — отсрочку не брали, приостановки нет и счёт
пуст. Строка приостановки живёт и вне приостановки — ради счёта дней и
израсходованного за период; новый период её снимает целиком.

Истории — аудит: эпизод уходит в историю перед тем, как его строка меняется
или уходит; моменты закрытия ставит вызывающий (часы модуля).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import ContextManager, Final, Mapping

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

_STATE: Final = (
    "SELECT s.client_id, s.period_start, s.period_end, s.period_kind, s.status, s.notified_thresholds, "
    "g.grace_used, g.grace_pending_cut, p.pause_active_since, p.pause_reserved_days, p.pause_used_days, "
    "p.pause_balance_days, p.pause_mode, p.pause_saved_end "
    "FROM client_subscription s "
    "LEFT JOIN client_grace g ON g.client_id = s.client_id "
    "LEFT JOIN client_pause p ON p.client_id = s.client_id")

# столбцы срока, которые модуль правит на месте
_SUB_COLUMNS: Final = frozenset({"period_start", "period_end", "period_kind", "status"})
# таблицы модуля, чьи колонки прежний слой базы правит точечно; ленивые строки заводятся при первой записи
_ROWS: Final = frozenset({"client_subscription", "client_grace", "client_pause"})
_LAZY: Final = frozenset({"client_grace", "client_pause"})
# истории модуля, которые чистит срок хранения
_HISTORIES: Final = frozenset({"client_pause_histories", "client_grace_histories", "client_subscription_histories"})


@dataclass(frozen=True)
class State:
    """Срок профиля с отсрочкой и приостановкой — как лежит в базе."""
    profile: int
    start: str | None
    end: str | None
    kind: str | None
    status: str
    notified: frozenset[int]                      # пороги истечения, о которых уже сказано (минуты)
    grace_used: bool
    grace_cut: int                                # долг отсрочки, секунд
    pause_since: str | None                       # идёт приостановка — с этого момента
    pause_reserved: int
    pause_used: int
    pause_balance: int
    pause_mode: str | None
    pause_saved_end: str | None

    @property
    def paused(self) -> bool:
        return bool(self.pause_since)

    @property
    def open_admin(self) -> bool:
        """Открытая приостановка администратора: конец пуст, настоящий — сохранённый."""
        return self.paused and self.pause_mode == "admin_open"

    @property
    def effective_end(self) -> str | None:
        """Конец «по-настоящему»: у открытой приостановки — сохранённый."""
        if self.pause_mode == "admin_open" and self.pause_saved_end:
            return self.pause_saved_end
        return self.end


def _csv(text: object) -> frozenset[int]:
    return frozenset(int(x) for x in str(text or "").split(",") if x.strip())


def _state(row: sqlite3.Row) -> State:
    return State(profile=int(row["client_id"]), start=row["period_start"], end=row["period_end"],
                 kind=row["period_kind"], status=str(row["status"]), notified=_csv(row["notified_thresholds"]),
                 grace_used=bool(row["grace_used"] or 0), grace_cut=int(row["grace_pending_cut"] or 0),
                 pause_since=row["pause_active_since"], pause_reserved=int(row["pause_reserved_days"] or 0),
                 pause_used=int(row["pause_used_days"] or 0), pause_balance=int(row["pause_balance_days"] or 0),
                 pause_mode=row["pause_mode"], pause_saved_end=row["pause_saved_end"])


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)
        self._kernel: Final = kernel

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── чтение ───────────────────────────────────────────────────────────────

    def state(self, profile: int) -> State | None:
        row = self._q(_STATE + " WHERE s.client_id = ?", (profile,)).fetchone()
        return None if row is None else _state(row)

    def states(self) -> dict[int, State]:
        """Сроки всех профилей одним запросом — для тактов."""
        return {int(r["client_id"]): _state(r) for r in self._q(_STATE)}

    def by_code(self, code: str) -> int | None:
        """Профиль с идущей приостановкой и этим кодом выхода. Код вне
        приостановки недействителен; сравнение точное, с учётом регистра."""
        if not code:
            return None
        row = self._q("SELECT client_id FROM client_pause WHERE resume_code = ? "
                      "AND pause_active_since IS NOT NULL LIMIT 1", (code,)).fetchone()
        return None if row is None else int(row["client_id"])

    def code_live(self) -> bool:
        return self._q("SELECT 1 FROM client_pause WHERE pause_active_since IS NOT NULL "
                       "AND resume_code IS NOT NULL AND resume_code != '' LIMIT 1").fetchone() is not None

    # ── срок ─────────────────────────────────────────────────────────────────

    def sub_start(self, profile: int, start: str, end: str | None, kind: str) -> None:
        """Первый период: строка срока заводится или переписывается целиком."""
        self._q("INSERT INTO client_subscription (client_id, period_start, period_end, period_kind, status, "
                "notified_thresholds) VALUES (?, ?, ?, ?, 'active', '') ON CONFLICT(client_id) DO UPDATE SET "
                "period_start = excluded.period_start, period_end = excluded.period_end, "
                "period_kind = excluded.period_kind, status = 'active', notified_thresholds = ''",
                (profile, start, end, kind))

    def sub_set(self, profile: int, fields: Mapping[str, object]) -> None:
        unknown = set(fields) - _SUB_COLUMNS
        if unknown:
            raise ValueError(f"срок: неизвестные поля {sorted(unknown)}")
        if not fields:
            return
        sets = ", ".join(f"{c} = ?" for c in fields)
        self._q(f"UPDATE client_subscription SET {sets} WHERE client_id = ?", (*fields.values(), profile))

    def notified_put(self, profile: int, thresholds: frozenset[int]) -> None:
        """Пороги, о которых сказано, — по возрастанию (так файл базы читается при разборе)."""
        self._q("UPDATE client_subscription SET notified_thresholds = ? WHERE client_id = ?",
                (",".join(str(x) for x in sorted(thresholds)), profile))

    # ── отсрочка ─────────────────────────────────────────────────────────────

    def grace_put(self, profile: int, used: bool, cut: int) -> None:
        self._q("INSERT INTO client_grace (client_id, grace_used, grace_pending_cut) VALUES (?, ?, ?) "
                "ON CONFLICT(client_id) DO UPDATE SET grace_used = excluded.grace_used, "
                "grace_pending_cut = excluded.grace_pending_cut", (profile, int(used), int(cut)))

    # ── приостановка ─────────────────────────────────────────────────────────

    def pause_put(self, profile: int, *, since: str | None, reserved: int, used: int, balance: int,
                  mode: str | None, saved_end: str | None = None, code: str | None = None) -> None:
        """Строка приостановки целиком: эпизод, счёт и код выхода."""
        self._q("INSERT INTO client_pause (client_id, pause_active_since, pause_reserved_days, pause_used_days, "
                "pause_balance_days, pause_mode, pause_saved_end, resume_code) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(client_id) DO UPDATE SET pause_active_since = excluded.pause_active_since, "
                "pause_reserved_days = excluded.pause_reserved_days, pause_used_days = excluded.pause_used_days, "
                "pause_balance_days = excluded.pause_balance_days, pause_mode = excluded.pause_mode, "
                "pause_saved_end = excluded.pause_saved_end, resume_code = excluded.resume_code",
                (profile, since, reserved, used, balance, mode, saved_end, code))

    def balance_put(self, profile: int, days: int) -> None:
        """Счёт дней — отдельно от эпизода: после нового периода строки нет, счёт кладётся заново."""
        self._q("INSERT INTO client_pause (client_id, pause_balance_days) VALUES (?, ?) "
                "ON CONFLICT(client_id) DO UPDATE SET pause_balance_days = excluded.pause_balance_days",
                (profile, max(0, int(days))))

    def saved_end_put(self, profile: int, end: str | None) -> None:
        """Сохранённый конец открытой приостановки администратора."""
        self._q("INSERT OR IGNORE INTO client_pause (client_id) VALUES (?)", (profile,))
        self._q("UPDATE client_pause SET pause_saved_end = ? WHERE client_id = ?", (end, profile))

    # ── истории ──────────────────────────────────────────────────────────────

    def pause_snapshot(self, profile: int, reason: str, at: str) -> None:
        """Эпизод приостановки — в историю; строка остаётся (израсходованное
        за период живёт до нового периода). Приостановки нет — ничего."""
        self._q("INSERT INTO client_pause_histories (client_id, pause_active_since, pause_reserved_days, "
                "pause_used_days, pause_balance_days, pause_mode, pause_saved_end, archived_at, close_reason) "
                "SELECT client_id, pause_active_since, pause_reserved_days, pause_used_days, pause_balance_days, "
                "pause_mode, pause_saved_end, ?, ? FROM client_pause "
                "WHERE client_id = ? AND pause_active_since IS NOT NULL AND pause_active_since != ''",
                (at, reason, profile))

    def pause_archive(self, profile: int, reason: str, at: str) -> None:
        """Новый период: эпизод — в историю, строка уходит вместе с израсходованным."""
        self.pause_snapshot(profile, reason, at)
        self._q("DELETE FROM client_pause WHERE client_id = ?", (profile,))

    def grace_archive(self, profile: int, reason: str, at: str) -> None:
        self._q("INSERT INTO client_grace_histories (client_id, grace_used, grace_pending_cut, archived_at, "
                "close_reason) SELECT client_id, grace_used, grace_pending_cut, ?, ? FROM client_grace "
                "WHERE client_id = ?", (at, reason, profile))
        self._q("DELETE FROM client_grace WHERE client_id = ?", (profile,))

    def sub_archive(self, profile: int, reason: str, at: str) -> None:
        """Снимок закрываемого периода; строка срока остаётся и меняется на месте."""
        self._q("INSERT INTO client_subscription_histories (client_id, period_start, period_end, period_kind, "
                "status, archived_at, close_reason) SELECT client_id, period_start, period_end, period_kind, "
                "status, ?, ? FROM client_subscription WHERE client_id = ?", (at, reason, profile))

    def history_purge(self, table: str, cutoff_iso: str, batch_size: int) -> int:
        """Пачка записей истории старше `cutoff_iso` — прочь; ответ — сколько снято."""
        if table not in _HISTORIES:
            raise ValueError(f"история {table!r} — не этого модуля")
        return int(self._q(f"DELETE FROM {table} WHERE rowid IN ("
                           f"  SELECT rowid FROM {table} WHERE archived_at < ? LIMIT ?)",
                           (cutoff_iso, batch_size)).rowcount)

    # ── прежний слой базы ────────────────────────────────────────────────────
    # Записи ниже зовутся в транзакции вызывающего (слой базы её открыл): своей у них нет.

    def sub_new(self, profile: int, start: str | None, end: str | None, kind: str | None) -> None:
        """Строка срока нового профиля."""
        self._q(
            "INSERT INTO client_subscription (client_id, period_start, period_end, "
            "period_kind, status) VALUES (?, ?, ?, ?, 'active')",
            (profile, start, end, kind))

    def sub_empty(self, profile: int) -> None:
        """Строка срока гостевого профиля — без периода."""
        self._q("INSERT INTO client_subscription (client_id, status) VALUES (?, 'active')", (profile,))

    def sub_service(self, profile: int) -> None:
        """Строка срока служебного профиля — без периода."""
        self._q(
            "INSERT INTO client_subscription (client_id, period_start, "
            "period_end, period_kind, status) VALUES (?, NULL, NULL, NULL, 'active')",
            (profile,))

    def notified_row(self, profile: int) -> sqlite3.Row | None:
        """Строка с перечнем порогов, о которых сказано (как лежит в базе)."""
        row: sqlite3.Row | None = self._q(
            "SELECT notified_thresholds FROM client_subscription WHERE client_id = ?",
            (profile,)).fetchone()
        return row

    def columns_put(self, table: str, profile: int, cols: Mapping[str, object]) -> None:
        """Точечная правка колонок строки профиля в таблице модуля; ленивая строка
        (отсрочка, приостановка) заводится, если её нет."""
        if table not in _ROWS:
            raise ValueError(f"таблица {table!r} — не этого модуля")
        if table in _LAZY:
            # гарантировать строку ленивой таблицы
            self._q(f"INSERT OR IGNORE INTO {table} (client_id) VALUES (?)", (profile,))
        assignments = ", ".join(f"{c} = ?" for c in cols)
        values = list(cols.values()) + [profile]
        self._db.conn().execute(f"UPDATE {table} SET {assignments} WHERE client_id = ?", values)
