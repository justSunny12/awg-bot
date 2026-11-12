"""reserve.py — резерв: строка пары и месячный итог трафика через резерв.

`Store` — запросы модуля пары над ядром: свои таблицы (`reserve_peer`,
`reserve_traffic_monthly`) и чтение носителя роли администратора второго
сервера у идентичности (реестр владения называет пару в `reads`). `ReserveMixin`
— прежние имена `Database` над ним: транзакции, роль у идентичности, ответы
прежнего вида.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Final, Mapping, Optional

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

# Сосед прежнего слоя: имя ставит сборка прежнего пути (awgbot/infra/db/reserve.py) при импорте —
# модуль его не импортирует.
_now_iso: Any = None                                # awgbot.util.timeutil.now_iso

_PEER_COLS: Final = ("id", "name", "host", "pair_if", "pair_port", "peer_port", "pair_cidr", "listener",
                     "bot_username", "created_at")


class Store:
    def __init__(self, kernel: Kernel) -> None:
        self._db: Final = storebase.Store(kernel)

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── строка пары (записи — в транзакции вызывающего) ──────────────────────

    def peer(self) -> tuple[object, ...] | None:
        row = self._q("SELECT " + ", ".join(_PEER_COLS) + " FROM reserve_peer LIMIT 1").fetchone()
        return None if not row else tuple(row)

    def peer_present(self) -> bool:
        return self._q("SELECT 1 FROM reserve_peer LIMIT 1").fetchone() is not None

    def peer_drop(self) -> None:
        self._q("DELETE FROM reserve_peer")

    def peer_insert(self, name: str, host: str, pair_if: str, pair_port: int, peer_port: int, pair_cidr: str,
                    listener: int, bot_username: str, at: str) -> int:
        cur = self._q(
            "INSERT INTO reserve_peer (name, host, pair_if, pair_port, peer_port, pair_cidr, listener, "
            "bot_username, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, host, pair_if, pair_port, peer_port, pair_cidr, listener, bot_username, at))
        return int(cur.lastrowid)  # type: ignore[arg-type]  # вставка строки номер даёт всегда

    def peer_put(self, fields: Mapping[str, object]) -> None:
        """Точечная правка колонок строки пары (имена называет вызывающий)."""
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._q(f"UPDATE reserve_peer SET {sets}", tuple(fields.values()))

    # ── администратор второго сервера у идентичности ─────────────────────────

    def peer_admin_subjects(self, *, ordered: bool) -> list[tuple[object, ...]]:
        """Номера аккаунтов участника с ролью `peer_admin`; `ordered` — по порядку привязок."""
        if ordered:
            return [tuple(r) for r in self._q(
                "SELECT i.subject FROM participant_roles r JOIN identities i ON i.participant_id = r.participant_id "
                "AND i.provider = 'telegram' WHERE r.role = 'peer_admin' ORDER BY i.id").fetchall()]
        return [tuple(r) for r in self._q(
            "SELECT i.subject FROM participant_roles r JOIN identities i ON i.participant_id = r.participant_id "
            "AND i.provider = 'telegram' WHERE r.role = 'peer_admin'").fetchall()]

    # ── база прежней схемы (до шага 1): администратор пары ещё в строке пары ──

    def former_schema(self) -> bool:
        """Таблицы ролей идентичности в базе нет — шаг схемы 1 ещё впереди."""
        return self._q("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'participant_roles'"
                       ).fetchone() is None

    def former_columns(self) -> set[str]:
        return {str(r[1]) for r in self._q("PRAGMA table_info(reserve_peer)")}

    def former_peer_admin(self) -> tuple[object, ...] | None:
        row = self._q("SELECT peer_admin_id FROM reserve_peer LIMIT 1").fetchone()
        return None if row is None else tuple(row)

    # ── месячный итог трафика через резерв ───────────────────────────────────

    def traffic_put(self, month: str, direction: str, rx: int, tx: int, at: str) -> None:
        """Одна строка на месяц и направление; повтор — замена (в транзакции вызывающего)."""
        self._q("DELETE FROM reserve_traffic_monthly WHERE month = ? AND dir = ?", (month, direction))
        self._q("INSERT INTO reserve_traffic_monthly (month, dir, rx, tx, archived_at) VALUES (?, ?, ?, ?, ?)",
                (month, direction, rx, tx, at))

    def traffic_months(self, limit: int) -> list[tuple[object, ...]]:
        return [tuple(r) for r in self._q(
            "SELECT month, dir, rx, tx, archived_at FROM reserve_traffic_monthly "
            "ORDER BY month DESC, dir LIMIT ?", (limit,)).fetchall()]


class ReserveMixin:

    @property
    def _pair(self) -> Store:
        """Хранилище модуля пары на ядре этой базы — одно на экземпляр."""
        store = self.__dict__.get("_pair_store")
        if store is None:
            store = self.__dict__["_pair_store"] = Store(self._kernel)
        return store

    # ── пара ─────────────────────────────────────────────────────────────────

    _PEER_COLS = _PEER_COLS

    def reserve_peer(self) -> Optional[dict]:
        """Пара (в первой версии — одна строка) или None. `peer_admin_id` в ответе —
        аккаунт Telegram администратора второго сервера (участник с ролью
        `peer_admin` у идентичности), как раньше поле строки."""
        row = self._pair.peer()
        if not row:
            return None
        out = dict(zip(self._PEER_COLS, row))
        out["peer_admin_id"] = self.reserve_peer_admin_id()
        return out

    def reserve_peer_set(self, *, name: str, host: str, pair_if: str, pair_port: int, peer_port: int,
                         pair_cidr: str, listener: bool, bot_username: str = "", peer_admin_id: int = 0) -> int:
        """Создать или заменить строку пары (одна на сервер)."""
        with self._tx(immediate=True):
            self._pair.peer_drop()
            rowid = self._pair.peer_insert(name, host, pair_if, int(pair_port), int(peer_port), pair_cidr,
                                           1 if listener else 0, bot_username, _now_iso())
            self._peer_admin_put(int(peer_admin_id))
            return rowid

    def reserve_peer_update(self, **fields) -> None:
        """Точечно: имя, адрес, @бот, admin_id другой стороны."""
        allowed = {k: v for k, v in fields.items() if k in ("name", "host", "bot_username", "peer_port")}
        with self._tx(immediate=True):
            if allowed:
                self._pair.peer_put(allowed)
            if "peer_admin_id" in fields:
                self.reserve_peer_admin_set(int(fields["peer_admin_id"] or 0))

    # Администратор второго сервера вне слоя базы читается и меняется этой парой
    # (и аргументом создания пары): где он хранится — забота слоя базы, вызывающим
    # нужен лишь его Telegram-аккаунт, а не поле строки пары.

    def reserve_peer_admin_id(self) -> int:
        """Telegram-аккаунт администратора второго сервера пары (0 — пары нет или он не назван)."""
        pair = self._pair
        if pair.former_schema():
            # База прежней схемы (инструмент терминала до первого старта службы — шаги схемы исполняет
            # только она): администратор пары ещё в строке пары. Отказ здесь читался бы как «пары нет» —
            # и сторож занятости резерва ответил бы «свободен» при живом переезде.
            cols = pair.former_columns()
            if "peer_admin_id" not in cols:
                return 0
            former = pair.former_peer_admin()
            return int(former[0] or 0) if former else 0
        rows = pair.peer_admin_subjects(ordered=True)
        if not rows or not pair.peer_present():
            return 0
        subjects = [int(r[0]) for r in rows]
        if len(subjects) > 1:
            # роль досталась участнику с несколькими аккаунтами (администратор этого сервера, у которого
            # аккаунт администратора второго — не основной): администратор второго сервера — тот аккаунт,
            # который назвала пара, а не первый по времени
            named = self._peer_admin_named()
            if named in subjects:
                return named
        return subjects[0]

    def reserve_peer_admin_ids(self) -> frozenset[int]:
        """Все аккаунты Telegram участника с ролью администратора второго сервера пары: роль
        узнаётся по любому из них, не только по основному (пусто — пары нет или он не назван)."""
        pair = self._pair
        if pair.former_schema():
            one = self.reserve_peer_admin_id()            # база прежней схемы: одно число в строке пары
            return frozenset({one}) if one else frozenset()
        if not pair.peer_present():
            return frozenset()
        rows = pair.peer_admin_subjects(ordered=False)
        return frozenset(int(r[0]) for r in rows)

    def _peer_admin_named(self) -> int:
        """Аккаунт, которым пара назвала администратора второго сервера (0 — не записан):
        номер основной привязки — и у записи прежнего вида, и рядом с описателем новой формы."""
        import json
        raw = self.get_state("rsv_peer_admin") or ""
        try:
            data = json.loads(raw) if raw.startswith("{") else {}
        except ValueError:
            data = {}
        try:
            return int(data.get("admin_id") or 0) if isinstance(data, dict) else 0
        except (TypeError, ValueError):
            return 0

    def reserve_peer_admin_set(self, tg_id: int) -> None:
        """Назначить администратора второго сервера (строки пары нет — записывать некуда)."""
        with self._tx(immediate=True):
            if not self._pair.peer_present():
                return
            self._peer_admin_put(int(tg_id))

    def _peer_admin_put(self, tg_id: int) -> None:
        """Роль `peer_admin` — участнику с этим аккаунтом Telegram (0 — никому). Аккаунт
        уже у участника (пользователь или администратор этого сервера) — роль
        получает он; иначе участник заводится. Прежний носитель роли, оставшийся
        без профиля и без ролей, убирается. Зовётся в транзакции."""
        cur = self._connection()
        prev = self._ident.holder("peer_admin")
        new = None
        if tg_id:
            new = self._ident.owner("telegram", str(int(tg_id)))
            if new is None:
                at = _now_iso()
                new = self._ident.participant_new(at)
                self._ident.bind(new, "telegram", str(int(tg_id)), at)
            self._ident.grant(new, "peer_admin")
        if prev is not None and prev != new:
            self._ident.ungrant(prev, "peer_admin")
            self._participant_gc(cur, prev)

    def reserve_peer_delete(self) -> None:
        with self._tx(immediate=True):
            self._pair.peer_drop()
            self._peer_admin_put(0)                       # пары нет — нет и её администратора

    # ── месячный итог трафика через резерв ───────────────────────────────────

    def reserve_traffic_archive(self, month: str, direction: str, rx: int, tx: int) -> None:
        """Закрыть месяц: одна строка на месяц и направление (`out` — мои у
        резерва, `in` — его у меня); повтор — замена."""
        with self._tx():
            self._pair.traffic_put(month, direction, int(rx), int(tx), _now_iso())

    def reserve_traffic_months(self, limit: int = 12) -> list[dict]:
        rows = self._pair.traffic_months(int(limit))
        return [dict(zip(("month", "dir", "rx", "tx", "archived_at"), r)) for r in rows]
