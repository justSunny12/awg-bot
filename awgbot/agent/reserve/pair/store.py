"""reserve.py — резерв: строка пары и месячный итог трафика через резерв."""

from __future__ import annotations

from typing import Any, Optional

# Сосед прежнего слоя: имя ставит сборка прежнего пути (awgbot/infra/db/reserve.py) при импорте —
# модуль его не импортирует.
_now_iso: Any = None                                # awgbot.util.timeutil.now_iso


class ReserveMixin:

    # ── пара ─────────────────────────────────────────────────────────────────

    _PEER_COLS = ("id", "name", "host", "pair_if", "pair_port", "peer_port", "pair_cidr", "listener",
                  "bot_username", "created_at")

    def reserve_peer(self) -> Optional[dict]:
        """Пара (в первой версии — одна строка) или None. `peer_admin_id` в ответе —
        аккаунт Telegram администратора второго сервера (участник с ролью
        `peer_admin` у идентичности), как раньше поле строки."""
        row = self._connection().execute("SELECT " + ", ".join(self._PEER_COLS) + " FROM reserve_peer LIMIT 1").fetchone()
        if not row:
            return None
        out = dict(zip(self._PEER_COLS, row))
        out["peer_admin_id"] = self.reserve_peer_admin_id()
        return out

    def reserve_peer_set(self, *, name: str, host: str, pair_if: str, pair_port: int, peer_port: int,
                         pair_cidr: str, listener: bool, bot_username: str = "", peer_admin_id: int = 0) -> int:
        """Создать или заменить строку пары (одна на сервер)."""
        with self._tx(immediate=True) as c:
            c.execute("DELETE FROM reserve_peer")
            cur = c.execute(
                "INSERT INTO reserve_peer (name, host, pair_if, pair_port, peer_port, pair_cidr, listener, "
                "bot_username, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (name, host, pair_if, int(pair_port), int(peer_port), pair_cidr, 1 if listener else 0,
                 bot_username, _now_iso()))
            self._peer_admin_put(int(peer_admin_id))
            return int(cur.lastrowid)

    def reserve_peer_update(self, **fields) -> None:
        """Точечно: имя, адрес, @бот, admin_id другой стороны."""
        allowed = {k: v for k, v in fields.items() if k in ("name", "host", "bot_username", "peer_port")}
        with self._tx(immediate=True) as c:
            if allowed:
                sets = ", ".join(f"{k} = ?" for k in allowed)
                c.execute(f"UPDATE reserve_peer SET {sets}", tuple(allowed.values()))
            if "peer_admin_id" in fields:
                self.reserve_peer_admin_set(int(fields["peer_admin_id"] or 0))

    # Администратор второго сервера вне слоя базы читается и меняется этой парой
    # (и аргументом создания пары): где он хранится — забота слоя базы, вызывающим
    # нужен лишь его Telegram-аккаунт, а не поле строки пары.

    def reserve_peer_admin_id(self) -> int:
        """Telegram-аккаунт администратора второго сервера пары (0 — пары нет или он не назван)."""
        con = self._connection()
        if con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'participant_roles'").fetchone() is None:
            # База прежней схемы (инструмент терминала до первого старта службы — шаги схемы исполняет
            # только она): администратор пары ещё в строке пары. Отказ здесь читался бы как «пары нет» —
            # и сторож занятости резерва ответил бы «свободен» при живом переезде.
            cols = {str(r[1]) for r in con.execute("PRAGMA table_info(reserve_peer)")}
            if "peer_admin_id" not in cols:
                return 0
            former = con.execute("SELECT peer_admin_id FROM reserve_peer LIMIT 1").fetchone()
            return int(former[0] or 0) if former else 0
        rows = con.execute(
            "SELECT i.subject FROM participant_roles r JOIN identities i ON i.participant_id = r.participant_id "
            "AND i.provider = 'telegram' WHERE r.role = 'peer_admin' ORDER BY i.id").fetchall()
        if not rows or con.execute("SELECT 1 FROM reserve_peer LIMIT 1").fetchone() is None:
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
        con = self._connection()
        if con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'participant_roles'").fetchone() is None:
            one = self.reserve_peer_admin_id()            # база прежней схемы: одно число в строке пары
            return frozenset({one}) if one else frozenset()
        if con.execute("SELECT 1 FROM reserve_peer LIMIT 1").fetchone() is None:
            return frozenset()
        rows = con.execute(
            "SELECT i.subject FROM participant_roles r JOIN identities i ON i.participant_id = r.participant_id "
            "AND i.provider = 'telegram' WHERE r.role = 'peer_admin'").fetchall()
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
        with self._tx(immediate=True) as c:
            if c.execute("SELECT 1 FROM reserve_peer LIMIT 1").fetchone() is None:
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
        with self._tx(immediate=True) as c:
            c.execute("DELETE FROM reserve_peer")
            self._peer_admin_put(0)                       # пары нет — нет и её администратора

    # ── месячный итог трафика через резерв ───────────────────────────────────

    def reserve_traffic_archive(self, month: str, direction: str, rx: int, tx: int) -> None:
        """Закрыть месяц: одна строка на месяц и направление (`out` — мои у
        резерва, `in` — его у меня); повтор — замена."""
        with self._tx() as c:
            c.execute("DELETE FROM reserve_traffic_monthly WHERE month = ? AND dir = ?", (month, direction))
            c.execute("INSERT INTO reserve_traffic_monthly (month, dir, rx, tx, archived_at) VALUES (?, ?, ?, ?, ?)",
                      (month, direction, int(rx), int(tx), _now_iso()))

    def reserve_traffic_months(self, limit: int = 12) -> list[dict]:
        rows = self._connection().execute(
            "SELECT month, dir, rx, tx, archived_at FROM reserve_traffic_monthly "
            "ORDER BY month DESC, dir LIMIT ?", (int(limit),)).fetchall()
        return [dict(zip(("month", "dir", "rx", "tx", "archived_at"), r)) for r in rows]
