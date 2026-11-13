"""Стенд модуля блокировок агента: настоящий модуль профилей (стенд профилей),
подставные устройства с масками, ядро-ворота, приостановка и подписка, актор
под рукой теста.

Кто есть на стенде:
- администратор — участник с ролью, профиль `admin_profile` (`telegram:1`);
- владелец — профиль `owner` (`telegram:500`), его устройства 40 и 41;
  устройство 40 передано держателю — профилю `holder` (`telegram:600`);
- чужой — профиль `stranger` (`telegram:700`);
- устройство 50 — в слоте шлюза (профиль администратора);
- устройство 41 в окне переезда — с двойником 141.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from awgbot.agent.access.model import Who
from awgbot.agent.blocks.model import BITS
from awgbot.agent.blocks.ops import Blocks, Look
from awgbot.agent.subscription.model import NOT_PAUSED, Pause, Resumed, Sub
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Actor
from tests.usersstand import UsersStand


@dataclass
class Dev:
    owner: int
    holder: int | None = None
    gateway: bool = False
    mask: int = 0
    twin: int | None = None


class Devices:
    def __init__(self) -> None:
        self.rows: dict[int, Dev] = {}
        self.writes: list[tuple[int, list[str], list[str]]] = []

    def address(self, device: int) -> str:
        return f"10.8.1.{device}"

    def _look(self, device: int) -> Look:
        d = self.rows[device]
        return Look(device=device, owner=d.owner, holder=d.holder, gateway=d.gateway,
                    reasons=tuple(w for w, b in BITS.items() if d.mask & b), address=self.address(device))

    def look(self, device: int) -> Look | None:
        return self._look(device) if device in self.rows else None

    def pair(self, device: int) -> list[Look]:
        twin = self.rows[device].twin
        return [self._look(device)] + ([self._look(twin)] if twin is not None else [])

    def of_profile(self, profile: int) -> list[int]:
        twins = {d.twin for d in self.rows.values() if d.twin is not None}
        return [i for i, d in sorted(self.rows.items()) if d.owner == profile and i not in twins]

    def mask_put(self, device: int, add: list[str], drop: list[str]) -> list[str]:
        self.writes.append((device, list(add), list(drop)))
        d = self.rows[device]
        d.mask = (d.mask | sum(BITS[w] for w in add)) & ~sum(BITS[w] for w in drop)
        return [w for w, b in BITS.items() if d.mask & b]


@dataclass
class Gate:
    closed: set[str] = field(default_factory=set)
    refuse: bool = False
    calls: list[tuple[str, str]] = field(default_factory=list)

    def close(self, address: str) -> bool:
        self.calls.append(("close", address))
        if self.refuse:
            return False
        self.closed.add(address)
        return True

    def open(self, address: str) -> bool:
        self.calls.append(("open", address))
        if self.refuse:
            return False
        self.closed.discard(address)
        return True


@dataclass
class Pauses:
    """Приостановка глазами модуля блокировок — три операции договора подписок. `entered` —
    кому и на сколько её поставил администратор; `running` — какая идёт у профиля (вид);
    `resumed` — кому и с какими словами сняли; `refuse` — отказ снятия (исключение)."""
    entered: list[tuple[int, int]] = field(default_factory=list)
    running: dict[int, str] = field(default_factory=dict)
    resumed: list[tuple[int, str | None, bool, bool]] = field(default_factory=list)
    refuse: Exception | None = None

    def get(self, profile: int) -> Sub:
        mode = self.running.get(profile)
        pause = None if mode is None else Pause(mode=mode, since="2026-01-01T00:00:00+00:00", reserved_days=0,
                                                saved_end=None)
        return Sub(profile=profile, kind="month", start=None, end=None, status="active", grace_used=False,
                   grace_debt_s=0, pause=pause, pause_balance=0, pause_used=0)

    def pause_admin(self, profile: int, days: int) -> int:
        self.entered.append((profile, days))
        self.running[profile] = "admin_fixed" if days else "admin_open"
        return days

    def resume(self, profile: int, by: str | None = None, owner: bool = False, tell: bool = True) -> Resumed:
        if self.refuse is not None:
            raise self.refuse
        if profile not in self.running:
            raise ApiError("failed", {"why": NOT_PAUSED})
        self.resumed.append((profile, by, owner, tell))
        del self.running[profile]
        return Resumed(profile=profile, days=0, end=None, tell=[])


@dataclass
class Standing:
    expired: set[int] = field(default_factory=set)
    paused: set[int] = field(default_factory=set)

    def is_expired(self, profile: int) -> bool:
        return profile in self.expired

    def is_paused(self, profile: int) -> bool:
        return profile in self.paused


class _StandingPort:
    def __init__(self, s: Standing) -> None:
        self._s = s

    def expired(self, profile: int) -> bool:
        return self._s.is_expired(profile)

    def paused(self, profile: int) -> bool:
        return self._s.is_paused(profile)


class BlocksStand:
    def __init__(self, path: Path) -> None:
        self.u = UsersStand(path)
        self.kernel = self.u.kernel
        u = self.u
        u.admin(1)
        self.admin_profile = u.users.admin_ensure().id
        self.owner = u.user(500, "Вера")
        self.stranger = u.user(700, "Чужой")
        _hp, self.holder = u.holder(600, "Пётр")
        self.devices = Devices()
        self.devices.rows = {40: Dev(self.owner, holder=self.holder), 41: Dev(self.owner, twin=141),
                             141: Dev(self.owner), 50: Dev(self.admin_profile, gateway=True),
                             60: Dev(self.admin_profile)}
        self.gate = Gate()
        self.pauses = Pauses()
        self.standing = Standing()
        self.actor = "telegram:1"
        self.blocks = Blocks(self.kernel, clock=u.clock, users=u.users, devices=self.devices, gate=self.gate,
                             pauses=lambda: self.pauses, standing=_StandingPort(self.standing), who=self.who)
        self.users = u.users

    WHO = {"admin": "telegram:1", "owner": "telegram:500", "holder": "telegram:600", "stranger": "telegram:700"}

    def who(self) -> Who:
        """Что сказал бы модуль прав об акторе стенда."""
        subject = self.actor.partition(":")[2]
        participant = self.u.ident.of_binding("telegram", subject)
        if participant is None:
            return Who(actor=Actor(self.actor), participant=None, roles=[], profile=None, holder=None, held=[],
                       name="")
        owned = self.u.users.of_participant(participant.id)
        roles = list(participant.roles) + (["user"] if owned.own else []) + (["holder"] if owned.holder else [])
        return Who(actor=Actor(self.actor), participant=participant.id, roles=roles,
                   profile=owned.own, holder=owned.holder, held=[], name=owned.name)

    def as_(self, who: str) -> "BlocksStand":
        self.actor = self.WHO[who]
        return self

    def mask(self, device: int) -> list[str]:
        return [w for w, b in BITS.items() if self.devices.rows[device].mask & b]

    def rows(self, sql: str, args: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        return self.u.rows(sql, args)

    def close(self) -> None:
        self.u.close()
