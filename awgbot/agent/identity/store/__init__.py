"""store — хранилище модуля identity: участники, роли, привязки, коды, счёт неверных кодов
администратора. Таблицы — `schema.py`.

Счёт неверных кодов администратора — ключ состояния модуля (`st_identity`): кто ошибся и когда,
одной записью. Запись — счётчик, а не данные установки: о смене данных она не говорит (вид
транзакции — у ядра), восстановление копии оставляет её как есть.
"""
from __future__ import annotations

import json
import sqlite3
from typing import ContextManager, Final, Mapping, Sequence

from awgbot.agent.kernel import storebase
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.kernel.wholedb import Ro

MODULE: Final = "identity"
MISSES: Final = "admin_code_misses"                     # актор → моменты его неверных кодов администратора

_BINDING: Final = "i.provider, i.subject, i.label, i.handle, i.seen_at, i.seen_by, i.created_at"
_CLAIM: Final = "code_sha256, purpose, target_id, mode, expires_at"

Row = sqlite3.Row                                       # строка запроса: столбцы — по именам


class AdminTaken(RuntimeError):
    """Вторая роль `admin`: администратор на установке один, и ни один путь модуля не вправе
    завести второго — это ошибка исполнителя, а не отказ."""


_MINE: Final = ("participants", "participant_roles", "identities", "claims")

class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False) -> None:
        self._db: Final = storebase.Store(kernel, module=MODULE)
        self._kernel: Final = kernel
        self._state: Final = State(kernel, "st_identity", owner=MODULE, strict=strict)

    def tx(self, *, immediate: bool = False) -> ContextManager[sqlite3.Cursor]:
        return self._db.tx(immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        """Пачка чтений одного ответа — состояние базы на вход."""
        return self._kernel.snapshot()

    def _q(self, sql: str, args: tuple[object, ...] = ()) -> sqlite3.Cursor:
        return self._db.conn().execute(sql, args)

    # ── участники ────────────────────────────────────────────────────────────

    def participant(self, pid: int) -> Row | None:
        row: Row | None = self._q("SELECT id, name, created_at FROM participants WHERE id = ?", (pid,)).fetchone()
        return row

    def participant_new(self, at: str, name: str = "") -> int:
        cur = self._q("INSERT INTO participants (name, created_at) VALUES (?, ?)", (name, at))
        return int(cur.lastrowid or 0)

    def participant_drop(self, pid: int) -> None:
        """Участник уходит со своими привязками и ролями — каскадом внешних ключей."""
        self._q("DELETE FROM participants WHERE id = ?", (pid,))

    # ── роли ─────────────────────────────────────────────────────────────────

    def roles(self, pid: int) -> list[str]:
        return [str(r["role"]) for r in self._q(
            "SELECT role FROM participant_roles WHERE participant_id = ? ORDER BY role", (pid,))]

    def admin(self) -> int | None:
        """Участник с ролью `admin`; он один."""
        row = self._q("SELECT participant_id FROM participant_roles WHERE role = 'admin' ORDER BY participant_id "
                      "LIMIT 1").fetchone()
        return None if row is None else int(row["participant_id"])

    def appoint(self, pid: int) -> None:
        """Роль `admin` — участнику; она уже у другого — `AdminTaken`."""
        other = self._q("SELECT participant_id FROM participant_roles WHERE role = 'admin' "
                        "AND participant_id != ? LIMIT 1", (pid,)).fetchone()
        if other is not None:
            raise AdminTaken(f"роль admin уже у участника {int(other['participant_id'])}")
        self._q("INSERT OR IGNORE INTO participant_roles (participant_id, role) VALUES (?, 'admin')", (pid,))

    # ── привязки ─────────────────────────────────────────────────────────────

    def bindings(self, pid: int) -> list[Row]:
        """Привязки участника по порядку появления."""
        return list(self._q(f"SELECT {_BINDING} FROM identities i WHERE i.participant_id = ? ORDER BY i.id", (pid,)))

    def binding(self, provider: str, subject: str) -> Row | None:
        row: Row | None = self._q(f"SELECT {_BINDING} FROM identities i WHERE i.provider = ? AND i.subject = ?",
                                  (provider, subject)).fetchone()
        return row

    def owner(self, provider: str, subject: str) -> int | None:
        """Участник привязки; `None` — привязки нет."""
        row = self._q("SELECT participant_id FROM identities WHERE provider = ? AND subject = ?",
                      (provider, subject)).fetchone()
        return None if row is None else int(row["participant_id"])

    def telegram_count(self, pid: int) -> int:
        row = self._q("SELECT COUNT(*) AS n FROM identities WHERE participant_id = ? AND provider = 'telegram'",
                      (pid,)).fetchone()
        return int(row["n"])

    def bind(self, pid: int, provider: str, subject: str, at: str, *, label: str = "", handle: str = "") -> None:
        self._q("INSERT INTO identities (participant_id, provider, subject, label, handle, seen_at, seen_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)", (pid, provider, subject, label, handle, at))

    def unbind(self, provider: str, subject: str) -> None:
        self._q("DELETE FROM identities WHERE provider = ? AND subject = ?", (provider, subject))

    def subject_taken(self, provider: str, subject: str) -> bool:
        """Привязка с таким именем у кого-то есть."""
        return self._q("SELECT 1 FROM identities WHERE provider = ? AND subject = ?",
                       (provider, subject)).fetchone() is not None

    def label(self, provider: str, subject: str, label: str, handle: str, at: str) -> bool:
        """Имя у поставщика и отметка сверки; отметку «написал» (`seen_by`) не трогает."""
        cur = self._q("UPDATE identities SET label = ?, handle = ?, seen_at = ? WHERE provider = ? AND subject = ?",
                      (label, handle, at, provider, subject))
        return cur.rowcount > 0

    def seen(self, provider: str, subject: str, label: str, handle: str, at: str, adapter: str) -> bool:
        """Имя у поставщика и отметка «написал адаптеру»."""
        cur = self._q("UPDATE identities SET label = ?, handle = ?, seen_at = ?, seen_by = ? "
                      "WHERE provider = ? AND subject = ?", (label, handle, at, adapter, provider, subject))
        return cur.rowcount > 0

    def mark(self, provider: str, subject: str, at: str, adapter: str) -> bool:
        """Отметка «написал адаптеру» без имени: имя привязки остаётся, каким записано."""
        cur = self._q("UPDATE identities SET seen_at = ?, seen_by = ? WHERE provider = ? AND subject = ?",
                      (at, adapter, provider, subject))
        return cur.rowcount > 0

    def stale(self, provider: str, before: str, limit: int) -> list[Row]:
        """Привязки поставщика, имя которых сверяли раньше `before` или никогда: никогда — первыми,
        затем по давности сверки."""
        return list(self._q(
            f"SELECT {_BINDING} FROM identities i WHERE i.provider = ? AND (i.seen_at IS NULL OR i.seen_at < ?) "
            "ORDER BY i.seen_at IS NOT NULL, i.seen_at, i.id LIMIT ?", (provider, before, limit)))

    # ── коды ─────────────────────────────────────────────────────────────────

    def claim(self, sha: str) -> Row | None:
        row: Row | None = self._q(f"SELECT {_CLAIM} FROM claims WHERE code_sha256 = ?", (sha,)).fetchone()
        return row

    def claims_of(self, purpose: str) -> list[Row]:
        """Цели и сроки кодов назначения — срок судит вызывающий по своим часам."""
        return list(self._q("SELECT target_id, expires_at FROM claims WHERE purpose = ? AND target_id IS NOT NULL",
                            (purpose,)))

    def claim_of(self, purpose: str, target: int) -> Row | None:
        row: Row | None = self._q(f"SELECT {_CLAIM} FROM claims WHERE purpose = ? AND target_id = ?",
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

    # ── счёт неверных кодов администратора ───────────────────────────────────

    def misses(self) -> dict[str, list[str]]:
        """Актор → моменты его неверных кодов, как записаны. Запись, которую не разобрать,
        читается пустой: счёт начинается заново, а не роняет предъявление."""
        raw = self._state.get(MISSES)
        if not raw:
            return {}
        try:
            found = json.loads(raw)
        except ValueError:
            return {}
        if not isinstance(found, dict):
            return {}
        return {str(actor): [str(at) for at in seen] for actor, seen in found.items() if isinstance(seen, list)}

    def misses_put(self, seen: Mapping[str, Sequence[str]]) -> None:
        """Счёт целиком; пустой — записи нет вовсе. То же значение не пишется. Зовётся в
        транзакции вызывающего."""
        if seen:
            body = json.dumps({actor: list(seen[actor]) for actor in sorted(seen)}, ensure_ascii=False)
            self._state.put(MISSES, body, skip_same=True)
        elif self._state.has(MISSES):
            self._state.delete(MISSES)

    # ── слияние восстанавливаемой копии: вторая база — только чтением ────────

    @staticmethod
    def other_admin(other: Ro) -> Row | None:
        """Участник с ролью `admin` второй базы; их несколько (роль правили руками) — с меньшим номером, а
        не какой попался: тот же выбор на каждом прогоне того же плана."""
        return other.one(_MINE, "SELECT p.id, p.name, p.created_at FROM participant_roles r JOIN participants p "
                         "ON p.id = r.participant_id WHERE r.role = 'admin' ORDER BY p.id LIMIT 1")

    @staticmethod
    def other_bindings(other: Ro, pid: int) -> list[Row]:
        return other.rows(_MINE, f"SELECT {_BINDING} FROM identities i WHERE i.participant_id = ? ORDER BY i.id",
                          (pid,))

    @staticmethod
    def other_admin_claims(other: Ro) -> list[Row]:
        return other.rows(_MINE, "SELECT code_sha256, mode, expires_at, created_by, created_at FROM claims "
                          "WHERE purpose = 'admin' ORDER BY code_sha256")

    def binding_put(self, pid: int, row: Row) -> None:
        """Привязка — участнику `pid` со всеми колонками `row`; была у другого — переходит."""
        self._q("INSERT INTO identities (participant_id, provider, subject, label, handle, seen_at, seen_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(provider, subject) DO UPDATE SET "
                "participant_id = excluded.participant_id, label = excluded.label, handle = excluded.handle, "
                "seen_at = excluded.seen_at, seen_by = excluded.seen_by, created_at = excluded.created_at",
                (pid, row["provider"], row["subject"], row["label"], row["handle"], row["seen_at"], row["seen_by"],
                 row["created_at"]))

    def admin_only(self, pid: int) -> None:
        """Роль `admin` — участнику `pid` и больше никому."""
        self._q("DELETE FROM participant_roles WHERE role = 'admin' AND participant_id != ?", (pid,))
        self._q("INSERT OR IGNORE INTO participant_roles (participant_id, role) VALUES (?, 'admin')", (pid,))


__all__ = ["AdminTaken", "MISSES", "MODULE", "Row", "Store"]
