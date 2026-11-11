"""Стенд модуля профилей агента: база ядра с таблицами идентичности и строками
профилей из схемы продукта, настоящая идентичность (код профиля достраивает
модуль профилей), подставные устройства, блокировки и строки соседей.

Кто есть на стенде с самого начала: служебный профиль (его заводит схема
продукта на старте) — больше никого. Людей заводят тесты: `pending` — профиль,
ждущий приглашения; `user` — предъявленное приглашение от `telegram:<id>`;
`holder` — профиль-держатель участника.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from awgbot.agent.devices.model import Removed
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.users.ops import Users
from awgbot.infra.db.schema import ddl
from awgbot.proto.errors import ApiError
from tests.identstand import T0, tg

_TABLES = ("clients", "clients_histories", "client_block_histories")


def schema(kernel: Kernel) -> None:
    """Таблицы идентичности и строк профиля — те же, что у продукта; служебный профиль."""
    with kernel.tx(immediate=True):
        con = kernel.conn()
        tables.ensure_identity(con)
        for stmt in ddl.statements():
            if any(f"CREATE TABLE IF NOT EXISTS {t} (" in stmt for t in _TABLES):
                con.execute(stmt)
        con.execute("INSERT INTO clients (name, device_limit, activation_status, is_service, created_at) "
                    "VALUES ('служебный', 0, 'active', 1, ?)", (T0.isoformat(),))


@dataclass
class Devices:
    """Подставные устройства: номер → (владелец, держатель). `stuck` — пир не снимается."""
    rows: dict[int, tuple[int, int | None]] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)
    stuck: set[int] = field(default_factory=set)
    calls: list[tuple[str, int, int | None]] = field(default_factory=list)

    def add(self, device: int, owner: int, holder: int | None = None, name: str = "") -> None:
        self.rows[device] = (owner, holder)
        self.names[device] = name or f"устройство {device}"

    def of_profile(self, profile: int) -> list[int]:
        return [d for d, (o, _h) in sorted(self.rows.items()) if o == profile]

    def held(self, holder: int) -> list[int]:
        return [d for d, (_o, h) in sorted(self.rows.items()) if h == holder]

    def remove(self, device: int) -> Removed:
        self.calls.append(("remove", device, None))
        if device in self.stuck:
            raise ApiError("failed", {"why": "core"})
        owner, holder = self.rows.pop(device)
        return Removed(device=device, name=self.names[device], profile=owner, holder=holder)

    def rehome(self, device: int, profile: int) -> None:
        self.calls.append(("rehome", device, profile))
        self.rows[device] = (profile, None)


@dataclass
class Blocks:
    """Подставные блокировки: записывают, какие устройства приводились к владельцу —
    и чей это был владелец в момент вызова (порядок «перенёс — привёл»)."""
    devices: Devices
    calls: list[tuple[int, int]] = field(default_factory=list)

    def device_inherit(self, device: int) -> list[str]:
        self.calls.append((device, self.devices.rows[device][0]))
        return []


class Profiles:
    """Строки соседей вокруг профиля: подписка и квота — здесь не нужны, профиль
    заводится строкой `clients`; удаление пишет в историю, как продукт."""

    def __init__(self, kernel: Kernel) -> None:
        self.kernel = kernel
        self.dropped: list[tuple[int, str]] = []
        self.routing: list[tuple[int, int]] = []

    def _insert(self, name: str, limit: int, kind: str, state: str) -> int:
        cur = self.kernel.conn().execute(
            "INSERT INTO clients (name, device_limit, activation_status, is_service, created_at, kind) "
            "VALUES (?, ?, ?, 0, ?, ?)", (name, limit, state, T0.isoformat(), kind))
        return int(cur.lastrowid or 0)

    def new(self, name: str, device_limit: int) -> int:
        with self.kernel.tx():
            return self._insert(name, device_limit, "owner", "pending")

    def guest_new(self, name: str) -> int:
        with self.kernel.tx():
            return self._insert(name, 0, "guest", "active")

    def drop(self, profile: int, reason: str) -> None:
        with self.kernel.tx():
            # история — с аккаунтом участника на момент удаления: участник должен быть ещё при профиле
            who = self.kernel.conn().execute(
                "SELECT i.provider || ':' || i.subject FROM clients c JOIN identities i "
                "ON i.participant_id = c.participant_id WHERE c.id = ? ORDER BY i.id LIMIT 1", (profile,)).fetchone()
            self.kernel.conn().execute(
                "INSERT INTO clients_histories (client_id, who, name, device_limit, block_reason, is_service, "
                "created_at, archived_at, close_reason) SELECT id, ?, name, device_limit, block_reason, is_service, "
                "created_at, ?, ? FROM clients WHERE id = ?",
                (who[0] if who else None, T0.isoformat(), reason, profile))
            self.kernel.conn().execute("DELETE FROM clients WHERE id = ?", (profile,))
        self.dropped.append((profile, reason))

    def routing_move(self, source: int, target: int) -> None:
        self.routing.append((source, target))


class UsersStand:
    def __init__(self, path: Path) -> None:
        self.kernel = Kernel(path, busy_timeout_ms=50)
        schema(self.kernel)
        self.at = T0
        self.actor: str | None = "telegram:100"
        clock = self.clock = Clock(now=lambda: self.at)
        self.devices = Devices()
        self.blocks = Blocks(self.devices)
        self.profiles = Profiles(self.kernel)
        self.ident = Identity(self.kernel, clock=clock, actor=lambda: self.actor,
                              completes={"profile": lambda c: self.users.claimed(c)},
                              profiled=lambda p: self.users.of_participant(p).own is not None)
        self.users = Users(self.kernel, clock=clock, identity=self.ident, devices=self.devices, blocks=self.blocks,
                           profiles=self.profiles, actor=lambda: self.actor)

    # ── люди ─────────────────────────────────────────────────────────────────
    def pending(self, name: str = "Вера", limit: int = 2) -> tuple[int, str]:
        created = self.users.create(name, limit)
        return created.profile.id, created.invite.code

    def claim(self, code: str, subject: int | str) -> object:
        prev = self.actor
        self.actor = f"telegram:{subject}"
        try:
            return self.ident.claim(code)
        finally:
            self.actor = prev

    def user(self, subject: int, name: str = "Вера", limit: int = 2) -> int:
        profile, code = self.pending(name, limit)
        self.claim(code, subject)
        return profile

    def holder(self, subject: int, name: str = "Пётр") -> tuple[int, int]:
        """Участник с привязкой и только профилем-держателем: (участник, профиль)."""
        with self.kernel.tx(immediate=True):
            pid = self.kernel.conn().execute("INSERT INTO participants (name, created_at) VALUES ('', ?)",
                                             (T0.isoformat(),)).lastrowid
            self.kernel.conn().execute(
                "INSERT INTO identities (participant_id, provider, subject, label, handle, seen_at, created_at) "
                "VALUES (?, 'telegram', ?, '', '', NULL, ?)", (pid, str(subject), T0.isoformat()))
        profile = self.users.holder_ensure(int(pid or 0), name)
        return int(pid or 0), profile.id

    def admin(self, subject: int = 1) -> int:
        """Участник с ролью администратора (по привязке Telegram)."""
        return self.ident.admin_put([tg(subject, "Анна")]).id

    def rows(self, sql: str, args: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        return [tuple(r) for r in self.kernel.conn().execute(sql, args)]

    def close(self) -> None:
        self.kernel.close()
