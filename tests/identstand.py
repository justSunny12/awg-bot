"""Стенд модуля идентичности агента: пустая база ядра с таблицами
идентичности, часы и актор под рукой теста, подставные достройщики.

Достройщик пишет свою отметку в таблицу стенда (`done_marks`) той же
транзакцией, что и `claim`, — по ней видно, откатилась ли его работа вместе с
отказом.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from awgbot.agent.identity.model import BindingRef, Claimed
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.proto.errors import ApiError

T0 = datetime(2026, 11, 11, 12, 0, 0, tzinfo=STORE_TZ)


def tg(subject: str | int, label: str = "", handle: str = "") -> BindingRef:
    return BindingRef(provider="telegram", subject=str(subject), label=label, handle=handle)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Stand:
    def __init__(self, path: Path, *, purposes: tuple[str, ...] = ("profile", "holder"), profiled: Any = None,
                 peer_named: Any = None) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        with self.kernel.tx(immediate=True):
            tables.ensure_identity(self.kernel.conn())
            tables.ensure_state(self.kernel.conn())           # счёт неверных кодов администратора — ключ состояния
            self.kernel.conn().execute("CREATE TABLE done_marks (purpose TEXT, target INTEGER, participant INTEGER)")
        self.at = T0
        self.actor: str | None = "telegram:100"
        self.seen: list[Claimed] = []
        self.refuse: dict[str, ApiError] = {}
        completes = {p: self._completer(p) for p in purposes}
        self.ident = Identity(self.kernel, clock=Clock(now=lambda: self.at), actor=lambda: self.actor,
                              completes=completes, profiled=profiled, peer_named=peer_named)

    def _completer(self, purpose: str) -> Any:
        def done(claimed: Claimed) -> None:
            self.seen.append(claimed)
            self.kernel.conn().execute("INSERT INTO done_marks VALUES (?, ?, ?)",
                                       (claimed.purpose, claimed.target, claimed.participant))
            if purpose in self.refuse:
                raise self.refuse[purpose].copy()
        return done

    def tick(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)

    def moment(self, at: datetime | None = None) -> str:
        return (at or self.at).isoformat(timespec="seconds")

    def rows(self, sql: str, args: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        return [tuple(r) for r in self.kernel.conn().execute(sql, args)]

    def count(self, table: str) -> int:
        return int(self.kernel.conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def dump(self) -> dict[str, list[tuple[object, ...]]]:
        """Все строки таблиц идентичности и отметок — сравнить «ничего не изменилось»."""
        return {t: self.rows(f"SELECT * FROM {t} ORDER BY 1, 2")
                for t in ("participants", "participant_roles", "identities", "api_keys", "claims", "done_marks")}

    def as_actor(self, actor: str | None) -> "Stand":
        self.actor = actor
        return self

    def user(self, subject: str | int, target: int = 50) -> int:
        """Участник с привязкой Telegram — через приглашение профиля, как в жизни."""
        prev = self.actor
        code = self.ident.code_issue("profile", target).code
        self.actor = f"telegram:{subject}"
        try:
            return self.ident.claim(code).participant
        finally:
            self.actor = prev

    def plant_admin_code(self, code: str, mode: str, *, ttl: int = 600) -> None:
        """Код администратора в обход проверок выпуска — чтобы предъявить его в
        состоянии, в котором выпуск отказал бы."""
        with self.kernel.tx():
            self.kernel.conn().execute(
                "INSERT INTO claims (code_sha256, purpose, target_id, mode, expires_at, created_by, created_at) "
                "VALUES (?, 'admin', NULL, ?, ?, 'cli:root', ?)",
                (sha(code), mode, self.moment(self.at + timedelta(seconds=ttl)), self.moment()))

    def close(self) -> None:
        self.kernel.close()
