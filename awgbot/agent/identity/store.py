"""store.py — хранилище модуля identity: участники, роли, привязки, коды, ключи API.

Отозванный ключ API. Строка `api_keys` не знает участника — его знает привязка
`apikey:<id>`; поэтому строка привязки отозванного ключа остаётся в
`identities` как запись «чей был ключ» (её видят перечень ключей и уборка
участника), но привязкой больше не считается: каждое чтение привязок её
пропускает (`_LIVE`). Номер такого ключа второй раз не выдаётся.
"""
from __future__ import annotations

import sqlite3
from typing import ContextManager, Final

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel

# привязка — строка `identities`, кроме привязки отозванного ключа
_LIVE: Final = ("NOT (i.provider = 'apikey' AND i.subject IN "
                "(SELECT k.id FROM api_keys k WHERE k.revoked_at IS NOT NULL))")
_BINDING: Final = "i.provider, i.subject, i.label, i.handle, i.seen_at, i.created_at"

Row = sqlite3.Row                                       # строка запроса: столбцы — по именам


class AdminTaken(RuntimeError):
    """Вторая роль `admin`: администратор на установке один, и ни один путь
    модуля не вправе завести второго — это ошибка исполнителя, а не отказ."""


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

    # ── участники ────────────────────────────────────────────────────────────

    def participant(self, pid: int) -> Row | None:
        row: Row | None = self._q("SELECT id, name, created_at FROM participants WHERE id = ?",
                                          (pid,)).fetchone()
        return row

    def participant_new(self, at: str, name: str = "") -> int:
        cur = self._q("INSERT INTO participants (name, created_at) VALUES (?, ?)", (name, at))
        return int(cur.lastrowid or 0)

    def participant_drop(self, pid: int) -> None:
        """Участник уходит со всеми строками `identities` (каскад) и ключами API,
        отозванными тоже."""
        self._q("DELETE FROM api_keys WHERE id IN "
                "(SELECT i.subject FROM identities i WHERE i.participant_id = ? AND i.provider = 'apikey')", (pid,))
        self._q("DELETE FROM participants WHERE id = ?", (pid,))

    # ── роли ─────────────────────────────────────────────────────────────────

    def roles(self, pid: int) -> list[str]:
        return [str(r["role"]) for r in self._q(
            "SELECT role FROM participant_roles WHERE participant_id = ? ORDER BY role", (pid,))]

    def holder(self, role: str) -> int | None:
        """Носитель роли; у `admin` и `peer_admin` он один."""
        row = self._q("SELECT participant_id FROM participant_roles WHERE role = ? ORDER BY participant_id LIMIT 1",
                      (role,)).fetchone()
        return None if row is None else int(row["participant_id"])

    def grant(self, pid: int, role: str) -> None:
        if role == "admin":
            other = self._q("SELECT participant_id FROM participant_roles WHERE role = 'admin' "
                            "AND participant_id != ? LIMIT 1", (pid,)).fetchone()
            if other is not None:
                raise AdminTaken(f"роль admin уже у участника {int(other['participant_id'])}")
        self._q("INSERT OR IGNORE INTO participant_roles (participant_id, role) VALUES (?, ?)", (pid, role))

    def ungrant(self, pid: int, role: str) -> None:
        self._q("DELETE FROM participant_roles WHERE participant_id = ? AND role = ?", (pid, role))

    # ── привязки ─────────────────────────────────────────────────────────────

    def bindings(self, pid: int) -> list[Row]:
        """Привязки участника по порядку появления."""
        return list(self._q(f"SELECT {_BINDING} FROM identities i WHERE i.participant_id = ? AND {_LIVE} "
                            "ORDER BY i.id", (pid,)))

    def owner(self, provider: str, subject: str) -> int | None:
        """Участник привязки; `None` — привязки нет."""
        row = self._q(f"SELECT i.participant_id FROM identities i WHERE i.provider = ? AND i.subject = ? AND {_LIVE}",
                      (provider, subject)).fetchone()
        return None if row is None else int(row["participant_id"])

    def telegram_count(self, pid: int) -> int:
        row = self._q("SELECT COUNT(*) AS n FROM identities WHERE participant_id = ? AND provider = 'telegram'",
                      (pid,)).fetchone()
        return int(row["n"])

    def bind(self, pid: int, provider: str, subject: str, at: str, *, label: str = "", handle: str = "") -> None:
        self._q("INSERT INTO identities (participant_id, provider, subject, label, handle, seen_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, NULL, ?)", (pid, provider, subject, label, handle, at))

    def unbind(self, provider: str, subject: str) -> None:
        self._q("DELETE FROM identities WHERE provider = ? AND subject = ?", (provider, subject))

    def label(self, provider: str, subject: str, label: str, handle: str, at: str) -> bool:
        cur = self._q(f"UPDATE identities AS i SET label = ?, handle = ?, seen_at = ? "
                      f"WHERE i.provider = ? AND i.subject = ? AND {_LIVE}", (label, handle, at, provider, subject))
        return cur.rowcount > 0

    def subject_taken(self, provider: str, subject: str) -> bool:
        """Строка с таким именем есть — привязка или запись отозванного ключа."""
        return self._q("SELECT 1 FROM identities WHERE provider = ? AND subject = ?",
                       (provider, subject)).fetchone() is not None

    # ── коды ─────────────────────────────────────────────────────────────────

    def claim(self, sha: str) -> Row | None:
        row: Row | None = self._q(
            "SELECT code_sha256, purpose, target_id, mode, expires_at FROM claims WHERE code_sha256 = ?",
            (sha,)).fetchone()
        return row

    def claim_of(self, purpose: str, target: int) -> Row | None:
        row: Row | None = self._q(
            "SELECT code_sha256, purpose, target_id, mode, expires_at FROM claims WHERE purpose = ? AND target_id = ?",
            (purpose, target)).fetchone()
        return row

    def claim_put(self, sha: str, purpose: str, target: int | None, mode: str, expires: str | None,
                  by: str, at: str) -> None:
        self._q("INSERT INTO claims (code_sha256, purpose, target_id, mode, expires_at, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (sha, purpose, target, mode, expires, by, at))

    def claim_drop(self, sha: str) -> None:
        self._q("DELETE FROM claims WHERE code_sha256 = ?", (sha,))

    def claim_drop_target(self, purpose: str, target: int) -> bool:
        return self._q("DELETE FROM claims WHERE purpose = ? AND target_id = ?", (purpose, target)).rowcount > 0

    def claim_drop_admin(self) -> None:
        self._q("DELETE FROM claims WHERE purpose = 'admin'")

    def claim_retarget(self, sha: str, target: int) -> None:
        self._q("UPDATE claims SET target_id = ? WHERE code_sha256 = ?", (target, sha))

    # ── ключи API ────────────────────────────────────────────────────────────

    def key(self, kid: str) -> Row | None:
        row: Row | None = self._q(
            "SELECT k.id, k.sha256, k.created_at, k.last_used_at, k.revoked_at, i.participant_id "
            "FROM api_keys k LEFT JOIN identities i ON i.provider = 'apikey' AND i.subject = k.id "
            "WHERE k.id = ?", (kid,)).fetchone()
        return row

    def keys(self) -> list[Row]:
        """Все ключи, у которых известен участник, новые первыми."""
        return list(self._q(
            "SELECT k.id, k.created_at, k.last_used_at, k.revoked_at, i.participant_id "
            "FROM api_keys k JOIN identities i ON i.provider = 'apikey' AND i.subject = k.id "
            "ORDER BY k.created_at DESC, k.rowid DESC"))

    def key_taken(self, kid: str) -> bool:
        return self._q("SELECT 1 FROM api_keys WHERE id = ?", (kid,)).fetchone() is not None

    def key_put(self, kid: str, sha: str, at: str) -> None:
        self._q("INSERT INTO api_keys (id, sha256, created_at) VALUES (?, ?, ?)", (kid, sha, at))

    def key_used(self, kid: str, at: str) -> None:
        self._q("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (at, kid))

    def key_revoke(self, kid: str, at: str) -> bool:
        return self._q("UPDATE api_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                       (at, kid)).rowcount > 0
