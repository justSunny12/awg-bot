"""Журнал действий на настоящем диспетчере роли: действие без последствий для данных (`@act(journal=False)`) не
пишет строки и не стоит коммита, действие с последствиями пишется, отказ в праве у непишущегося — пишется.

Цена ошибки: каждое нажатие в боте («написал боту») и каждый замер — строка и коммит журнала действий, журнал
растёт от просмотра экранов до потолка и вытесняет строки о настоящих изменениях; либо чужая попытка отметить
чужую привязку не оставляет следа.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent import serve
from awgbot.agent.health.model import Resources
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Moment
from tests5.roles._make import Rig, assemble

PERSON = "telegram:5"
SEEN = {"provider": "telegram", "subject": "5", "label": "Ann", "handle": "", "adapter": "telegram:1"}


@pytest.fixture
def server(tmp_path, monkeypatch) -> Rig:
    """Роль сервера с актором вызова, как у входа процесса: чат есть только у неё, а «свою ли привязку отмечает
    человек» решает актор."""
    return assemble(tmp_path, monkeypatch, role="server", actor=call_actor)


def _disp(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Dispatcher:
    # права здесь не предмет: у стенда нет ни администратора, ни привязок
    monkeypatch.setattr(rig.assembled.guard, "authorize", lambda session, actor, op: None)
    return serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                            log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))


def _client(found: Dispatcher, cls: str) -> InProc:
    client = InProc(found, client=cls, part=cls, via=serve.PART)
    client.hello()
    return client


def _rows(rig: Rig) -> list[tuple[str, str, str]]:
    return [tuple(r) for r in rig.kernel.conn().execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _measured() -> Resources:
    return Resources(cpu=None, ram=None, disk=None, disk_avail=None, ram_total=None, ram_available=None, disks=[],
                     uptime=None, hostname=None, at=Moment("2026-12-25T10:00:00+03:00"), fresh=True)


def test_a_press_writes_no_line_and_costs_no_commit(server, monkeypatch):
    """«Написал боту» без привязки ничего не пишет и сам: ни строки журнала, ни коммита на нажатие."""
    bot = _client(_disp(server, monkeypatch), "bot")
    before = server.kernel.commits
    for _ in range(3):
        got, _ = bot.call("identity.seen", SEEN, actor=PERSON)
        assert got is False
    assert _rows(server) == []
    assert server.kernel.commits == before, "нажатие стоило коммита"


def test_a_measure_writes_no_line_neither_done_nor_failed(rig, monkeypatch):
    outcomes: list[Any] = [_measured(), ApiError("failed", {"why": "busy"})]

    def measure() -> Resources:
        got = outcomes.pop(0)
        if isinstance(got, ApiError):
            raise got
        return got
    monkeypatch.setattr(rig.assembled.of("health").api, "measure", measure)
    cli = _client(_disp(rig, monkeypatch), "cli")
    before = rig.kernel.commits
    cli.call("health.measure", {}, actor="cli:root")
    with pytest.raises(RemoteError):
        cli.call("health.measure", {}, actor="cli:root")
    assert outcomes == []
    assert _rows(rig) == []
    assert rig.kernel.commits == before, "замер стоил коммита журнала"


def test_an_action_with_consequences_is_written(rig, monkeypatch):
    monkeypatch.setattr(rig.assembled.of("peers").api, "restart", lambda: None)
    cli = _client(_disp(rig, monkeypatch), "cli")
    before = rig.kernel.commits
    cli.call("peers.restart", {}, actor="cli:root")
    assert _rows(rig) == [("cli:root", "peers.restart", "ok")]
    assert rig.kernel.commits == before + 1, "строка журнала — своим коммитом"


def test_a_refusal_in_right_of_a_quiet_action_is_written(server, monkeypatch):
    """Человек отмечает только свою привязку: попытка отметить чужую — след в журнале, хотя само «написал» не
    пишется."""
    bot = _client(_disp(server, monkeypatch), "bot")
    with pytest.raises(RemoteError) as caught:
        bot.call("identity.seen", {**SEEN, "subject": "6"}, actor=PERSON)
    assert (caught.value.name, caught.value.data.get("why")) == ("denied", "owner")
    assert _rows(server) == [(PERSON, "identity.seen", "denied")]
