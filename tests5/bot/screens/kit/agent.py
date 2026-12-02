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

import functools
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel import starts
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.idem import DbIdem
from awgbot.agent.identity import build as identity_build
from awgbot.agent.identity.model import PREFIX, Purpose
from awgbot.agent.kernel.wiring import Role
from awgbot.proto.transport.local import UnixServer
from tests5.kit import FakeClock
from tests5.kit.host import FakeHost
from tests5.roles._make import Rig, assemble, register

from .host import ServerHost

ZONE = "Asia/Yekaterinburg"            # пояс показа эталонов 4.2.0 (`config.TZ`): ключ `app.timezone` до сборки
# шаги старта роли сервера, чью сторону хоста модель хоста стенда ещё не отвечает (резолвер,
# сверка пиров с конфигом): главным они не нужны; перечень только сокращается — шаг, который
# прошёл, и новый непрошедший одинаково видны провалом. Своя роль — свой перечень (`up(unmodeled=…)`)
STARTS_UNMODELED = frozenset({"peers.sweep", "resolver.admin", "resolver.dropin"})
DRAIN_S = 10.0                       # предел провала: обновление адаптера канала после остановки слушателя


class Codes:
    """Выпуск кодов стенда: тело `TEST` и сквозной номер на все назначения (`CTEST0000001`, `FTEST0000002`, …) — как
    коды в лентах эталонов 4.2.0; форма — та же, что у случайных (буква назначения и `CODE_BODY` знаков)."""

    def __init__(self) -> None:
        self.n = 0

    def __call__(self, purpose: Purpose) -> str:
        self.n += 1
        return f"{PREFIX[purpose]}TEST{self.n:07d}"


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
             nets: Mapping[str, Any] | None = None, zone: str = ZONE,
             unmodeled: frozenset[str] = STARTS_UNMODELED) -> Agent:
    """Поднять роль и слушатель на `<sockdir>/agent.sock` (путь короче предела AF_UNIX). Регистрация — как у
    входа процесса: такты запоминаются планировщиком, но сами не идут — время двигает мир стенда. `zone` — пояс
    показа: настройка читается только при сборке, после подъёма его не сменить. `unmodeled` — шаги старта, которые
    у этой роли не проходят на модели хоста стенда (умолчание — перечень роли сервера)."""
    clock = clock if clock is not None else FakeClock()
    found = model if model is not None else ServerHost()
    if found.moment is None:
        found.moment = clock.moment
    host = found.fake()
    conf = Path(tmp_path) / "etc" / "agent" / "schedule.yaml"
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(f"timezone: {zone}\n", encoding="utf-8")
    # сборка роли зовёт сборку identity без выпуска кодов — его даёт стенд, подменой сборки до сборки роли
    monkeypatch.setattr(identity_build, "build", functools.partial(identity_build.build, new_code=Codes()))
    rig = assemble(tmp_path, monkeypatch, role, host=host, clock=clock,
                   nets=nets, actor=call_actor)
    register(rig)
    # шаги старта — как у входа процесса: без них нет того, что роль заводит сама (служебный профиль);
    # непрошедший шаг, которого нет в перечне неотвечаемых, у стенда — провал, а не строка журнала
    failed = starts.run(rig.assembled.modules, after_listen=False)
    log = Seen(rig.kernel, target_of=rig.assembled.guard.target_of, clock=rig.clock.now)
    seat = serve.Seat(rig.assembled)
    path = os.path.join(sockdir, "agent.sock")
    server = serve.listener(rig.assembled, bot_uid=os.getuid(), idem=DbIdem(rig.kernel), log=log, seat=seat,
                            path=path)
    await server.start()
    failed |= starts.run(rig.assembled.modules, after_listen=True)
    if failed != unmodeled:
        await server.close()
        rig.kernel.close()
        raise AssertionError(f"шаги старта не прошли: {sorted(failed)}, ждали {sorted(unmodeled)}")
    return Agent(rig, host, found, server, seat, log, path, rig.clock, dict(nets or {}))


async def down(agent: Agent) -> None:
    """Остановка — как у входа процесса: слушатель, начатые обновления адаптера канала, база."""
    try:
        await agent.server.close()
        await agent.seat.drain(DRAIN_S)
    finally:
        agent.rig.kernel.close()


__all__ = ["Agent", "Codes", "DRAIN_S", "STARTS_UNMODELED", "Seen", "ZONE", "down", "up"]
