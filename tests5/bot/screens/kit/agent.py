"""Агент стенда экранов: собранная роль над временной базой, подставная служба хоста над моделью хоста стенда и
настоящий слушатель сокета агента — тот, к которому бот ходит в работе.

    agent = await up(tmp_path, monkeypatch, sockdir)
    …                                  # бот соединяется с `agent.path`
    await down(agent)

Журнал действий — настоящий (`ActionLog` над базой роли), но то, что он записал, стенд видит и сам (`Seen.acts`):
читать таблицу журнала мимо операций стенду нельзя, а «каждое действие мира прошло провод и права» проверяется
по нему.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.kernel.wiring import Role
from awgbot.proto.transport.local import UnixServer
from tests5.kit import FakeClock
from tests5.kit.host import FakeHost
from tests5.roles._make import Rig, assemble, register

from .host import ServerHost

DRAIN_S = 10.0                       # предел провала: обновление адаптера канала после остановки слушателя


class Seen(ActionLog):
    """Журнал действий процесса, который помнит и свои строки: (актор, операция, исход)."""

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.acts: list[tuple[str, str, str]] = []

    def write(self, actor: str, op: str, *, target: str = "", outcome: str = "ok", req: str = "") -> None:
        super().write(actor, op, target=target, outcome=outcome, req=req)
        self.acts.append((actor, op, outcome))


@dataclass
class Agent:
    rig: Rig
    host: FakeHost
    model: ServerHost
    server: UnixServer
    seat: serve.Seat
    log: Seen
    path: str
    clock: FakeClock
    nets: dict[str, Any] = field(default_factory=dict)

    def api(self, module: str) -> Any:
        """Исполнитель модуля в процессе — для операций `@internal`, как их зовут такты и соседи."""
        return self.rig.assembled.of(module).api


async def up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sockdir: str, *, role: Role = "server",
             clock: FakeClock | None = None, model: ServerHost | None = None,
             nets: Mapping[str, Any] | None = None) -> Agent:
    """Поднять роль и слушатель на `<sockdir>/agent.sock` (путь короче предела AF_UNIX). Регистрация — как у
    входа процесса: такты запоминаются планировщиком, но сами не идут — время двигает мир стенда."""
    clock = clock if clock is not None else FakeClock()
    found = model if model is not None else ServerHost()
    if found.moment is None:
        found.moment = clock.moment
    host = found.fake()
    rig = assemble(tmp_path, monkeypatch, role, host=host, clock=clock,
                   nets=nets, actor=call_actor)
    register(rig)
    log = Seen(rig.kernel, target_of=rig.assembled.guard.target_of, clock=rig.clock.now)
    seat = serve.Seat(rig.assembled)
    path = os.path.join(sockdir, "agent.sock")
    server = serve.listener(rig.assembled, bot_uid=os.getuid(), idem=DbIdem(rig.kernel), log=log, seat=seat,
                            path=path)
    await server.start()
    return Agent(rig, host, found, server, seat, log, path, rig.clock, dict(nets or {}))


async def down(agent: Agent) -> None:
    """Остановка — как у входа процесса: слушатель, начатые обновления адаптера канала, база."""
    try:
        await agent.server.close()
        await agent.seat.drain(DRAIN_S)
    finally:
        agent.rig.kernel.close()


__all__ = ["Agent", "DRAIN_S", "Seen", "down", "up"]
