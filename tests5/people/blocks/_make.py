"""Догадки о сборке модуля blocks и подставной список блокировок службы хоста — в одном месте.

Что взято из договора: `blocks/api.py` — порт `Following` (что решает второй сервер пары; ролям без пары —
`blocks/serves.py::NotFollowing`), исполнения портов нижних `devices.Lifecycle` и `users.Dependents` —
`blocks/serves.py`; нужды от нижних — `users`, `devices`, `health.boot`, `access.whoami` (`people.md` §5.5);
сторона хоста — `fw.drop_get`, `fw.drop_put(addrs, gen)` (поколение не новее принятого — `stale`: перечитать и
повторить следующим), `fw.drop_live` (`people.md` §5.8); такт `blocks.sync` периода `monitor`.

Догадки (правятся здесь на стыке):
- `blocks/build.py::build(base, *, access, users, devices, health, host, following)`; `following` — `Bind`;
- сторона хоста — `blocks/_host/core.py::Core(host_client)` (как у прочих модулей с `_host`);
- `blocks/serves.py`: `Lifecycle(blocks_api)`, `Dependents(blocks_api)`, `NotFollowing()`.

`Drops` — подставное ядро за `fw.drop_*`: принятый список и поколение; `drop_put` с поколением не новее
принятого при другом списке — `stale`, как у службы хоста; `drop_live` — что стоит в ядре (по умолчанию —
принятое).
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Boot
from awgbot.core.fw.model import DropImage
from awgbot.proto.types import Applied, Moment
from tests5.kit import FakeHost, fake

BOOT_AT = Moment("2026-11-19T06:00:00+03:00")


class Drops:
    """Список блокировок ядра за службой хоста."""

    def __init__(self) -> None:
        self.host = FakeHost()
        self.gen = 0
        self.addrs: tuple[str, ...] = ()
        self.live: tuple[str, ...] | None = None          # `None` — в ядре ровно принятое
        self.host.answer_with("fw.drop_get", lambda: DropImage(gen=self.gen, addrs=self.addrs))
        self.host.answer_with("fw.drop_live", lambda: self.live if self.live is not None else self.addrs)
        self.host.answer_with("fw.drop_put", self._put)

    def _put(self, addrs: tuple[str, ...], gen: int) -> Applied:
        if tuple(addrs) == self.addrs:
            return Applied(changed=False, gen=self.gen)
        if gen <= self.gen:
            from awgbot.agent.kernel.host import HostRefusal, HostRefused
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
        """Операция отказывает, пока не `heal()`. У `FakeHost` обвязки нет `reset` — забываем исходы её
        сценарием (пробел обвязки, в отчёт)."""
        self.host._script.reset(op)
        self.host.refuse(op, code, why="connect")   # type: ignore[arg-type]

    def heal(self) -> None:
        h = self.host
        for op in ("fw.drop_get", "fw.drop_live", "fw.drop_put"):
            h._script.reset(op)
        h.answer_with("fw.drop_get", lambda: DropImage(gen=self.gen, addrs=self.addrs))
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


def ports(stack: Any) -> tuple[Drops, Health, Any]:
    drops = stack.ports.setdefault("drops", Drops())
    health = stack.ports.setdefault("health", Health())
    following = stack.ports.get("following")
    return drops, health, following


def build_blocks(stack: Any) -> Any:
    """Догадка: подпись сборки `blocks`."""
    from awgbot.agent.blocks import build as blocks_build
    from awgbot.agent.blocks._host import core as blocks_host
    drops, health, _ = ports(stack)
    return blocks_build.build(stack.base("blocks"), access=stack.access, users=stack.users, devices=stack.devices,
                              health=health.api, host=blocks_host.Core(drops.host),
                              following=stack.bind("blocks.following"))


def seal_blocks(stack: Any, dependents: list[Any]) -> None:
    from awgbot.agent.blocks import serves as blocks_serves
    following = stack.ports.get("following")
    stack.binds["blocks.following"].put(following if following is not None else blocks_serves.NotFollowing())
    dependents.append(blocks_serves.Dependents(stack.blocks))


def blocks_lifecycle(stack: Any) -> Any:
    from awgbot.agent.blocks import serves as blocks_serves
    return blocks_serves.Lifecycle(stack.blocks)


def following(addrs: list[str] | None) -> Any:
    """Порт `Following`: `None` — сервер не следует; список — адреса, закрытые у держателя данных."""
    f = fake(blocks_api.Following, "Following")
    f.answer("blocks", addrs)
    return f


__all__ = ["Drops", "Health", "blocks_lifecycle", "build_blocks", "following", "ports", "seal_blocks"]
