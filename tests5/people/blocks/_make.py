"""Догадки о сборке модуля blocks и подставной список блокировок службы хоста — в одном месте.

Что взято из договора: исполнения портов нижних `devices.Lifecycle` и `users.Dependents` —
`blocks/serves.py`; нужды от нижних — `users`, `devices`, `access.whoami`;
сторона хоста — `fw.drop_get`, `fw.drop_put(addrs, gen)` (поколение не новее принятого — `stale`: перечитать и
повторить следующим); такт `blocks.sync` периода `monitor`.

Догадки (правятся здесь на стыке):
- `blocks/build.py::build(base, *, access, users, devices, host, pauses)`;
- сторона хоста — `blocks/_host/core.py::Core(host_client)` (как у прочих модулей с `_host`);
- `blocks/serves.py`: `Lifecycle(blocks_api)`, `Dependents(blocks_api)`.

`Drops` — подставное ядро за `fw.drop_*`: принятый список и поколение; `drop_put` с поколением не новее
принятого при другом списке — `stale`, как у службы хоста; `drop_live` — что стоит в ядре (по умолчанию —
принятое; модуль blocks его не читает — по нему тесты видят, что закрыто). `Health` — загрузка хоста стендам,
которым она нужна (traffic); blocks её не спрашивает.
"""
from __future__ import annotations

from typing import Any, cast

from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Boot
from awgbot.core.fw.model import DropImage
from awgbot.proto.types import Addr4, Applied, Moment
from tests5.kit import FakeHost, fake

BOOT_AT = Moment("2026-11-19T06:00:00+03:00")


class Drops:
    """Список блокировок ядра за службой хоста."""

    def __init__(self) -> None:
        self.host = FakeHost()
        self.gen = 0
        self.addrs: tuple[str, ...] = ()
        self.live: tuple[str, ...] | None = None          # `None` — в ядре ровно принятое
        self.host.answer_with("fw.drop_get", lambda: DropImage(gen=self.gen, addrs=tuple(Addr4(a) for a in self.addrs)))
        self.host.answer_with("fw.drop_live", lambda: self.live if self.live is not None else self.addrs)
        self.host.answer_with("fw.drop_put", self._put)

    def _put(self, addrs: tuple[str, ...], gen: int) -> Applied:
        if tuple(addrs) == self.addrs:
            return Applied(changed=False, gen=self.gen)
        if gen <= self.gen:
            from awgbot.agent.kernel.host import HostRefused
            from awgbot.proto.errors import HostRefusal
            raise HostRefused(HostRefusal(op="fw.drop_put", code="stale", why="", detail=""))
        self.gen, self.addrs = gen, tuple(addrs)
        self.live = None
        return Applied(changed=True, gen=gen)

    def closed(self) -> set[str]:
        """Что закрыто в ядре сейчас."""
        return set(self.live if self.live is not None else self.addrs)

    def puts(self) -> list[Any]:
        return self.host.calls_of("fw.drop_put")

    def accepted_from_outside(self, addrs: tuple[str, ...]) -> None:
        """Чужой список принят мимо модуля (другой писатель, прежний процесс): поколение выше."""
        self.gen += 5
        self.addrs = tuple(addrs)

    def refuse(self, op: str, code: str = "unavailable") -> None:
        """Операция отказывает, пока не `heal()`."""
        self.host.reset(op).refuse(op, code, why="connect")   # type: ignore[arg-type]

    def heal(self) -> None:
        h = self.host
        for op in ("fw.drop_get", "fw.drop_live", "fw.drop_put"):
            h.reset(op)
        h.answer_with("fw.drop_get", lambda: DropImage(gen=self.gen, addrs=tuple(Addr4(a) for a in self.addrs)))
        h.answer_with("fw.drop_live", lambda: self.live if self.live is not None else self.addrs)
        h.answer_with("fw.drop_put", self._put)


class Health:
    """`health.boot()` — нынешняя загрузка хоста; `reboot()` — хост перезагрузился."""

    def __init__(self) -> None:
        self.n = 1
        self.api = fake(health_api.Api, "health.Api")
        self.api.answer_with("boot", lambda: Boot(id=f"boot-{self.n}", at=BOOT_AT))

    def reboot(self) -> None:
        self.n += 1


class AdminPauses:
    """Порт `blocks.Pauses` без подписок: на паузе администратора — профили из `admin`; `calls` — кого
    спрашивали, по порядку."""

    def __init__(self) -> None:
        self.admin: set[int] = set()
        self.calls: list[int] = []

    def by_admin(self, profile: Any) -> bool:
        self.calls.append(int(profile))
        return int(profile) in self.admin


def seal_pauses(stack: Any) -> None:
    """Порт `blocks.pauses`: подписки в стеке — их исполнение, иначе подставной `AdminPauses`
    (`stack.ports["pauses"]`)."""
    names = getattr(stack, "names", ())
    if "subscription" in names:
        from awgbot.agent.subscription import serves as subscription_serves
        stack.binds["blocks.pauses"].put(subscription_serves.Pauses(stack.subscription))
    else:
        stack.binds["blocks.pauses"].put(stack.ports.setdefault("pauses", AdminPauses()))


def ports(stack: Any) -> tuple[Drops, Health]:
    drops = stack.ports.setdefault("drops", Drops())
    health = stack.ports.setdefault("health", Health())
    return drops, health


def build_blocks(stack: Any) -> Any:
    """Догадка: подпись сборки `blocks`."""
    from awgbot.agent.blocks import build as blocks_build
    from awgbot.agent.blocks._host import core as blocks_host
    drops, _health = ports(stack)
    return blocks_build.build(stack.base("blocks"), access=stack.access, users=stack.users, devices=stack.devices,
                              host=blocks_host.Core(cast(Any, drops.host)),
                              pauses=stack.bind("blocks.pauses"))


def seal_blocks(stack: Any, dependents: list[Any]) -> None:
    from awgbot.agent.blocks import serves as blocks_serves
    dependents.append(blocks_serves.Dependents(stack.blocks))


def blocks_lifecycle(stack: Any) -> Any:
    from awgbot.agent.blocks import serves as blocks_serves
    return blocks_serves.Lifecycle(stack.blocks)


__all__ = ["AdminPauses", "Drops", "Health", "blocks_lifecycle", "build_blocks", "ports", "seal_blocks",
           "seal_pauses"]
