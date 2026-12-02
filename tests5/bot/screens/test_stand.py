"""Самопроверки стенда экранов: роль сервера собирается с моделью хоста и отвечает боту по сокету; мир идёт
только операциями (каждое его действие — в журнале действий агента от законного актора); часы мира назад не
идут; незаданная операция службы хоста — провал с её именем; `assemble` без новых параметров — прежняя сборка.

Цена ошибки: стенд, который собирает мир мимо операций, показывает экраны состояний, которых в работе не бывает;
стенд, который выдумывает ответ хоста, прячет вызов, о котором эталон ничего не знает.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.kernel.host import HostClient, HostRefused
from awgbot.bot.agent import acting
from awgbot.bot.middleware import route
from tests5.kit import FakeClock
from tests5.kit.clock import T0
from tests5.kit.script import Unprogrammed
from tests5.roles._make import assemble
from tests5.bot.screens.kit import world as w
from tests5.bot.screens.kit import world_gw
from tests5.bot.screens.kit.host import ANSWERS
from tests5.bot.screens.kit.shots import stand

STRANGER = 4040


async def test_the_role_answers_the_bot_by_its_socket_and_a_stranger_has_no_role(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        assert s.bot.role == "server" and s.bot.link.role == "server"
        with acting(f"telegram:{STRANGER}"):
            who = await s.bot.link.of(access_api.Api, "access").whoami()
        assert who.participant is None and who.roles == [] and route(who) is None


async def test_every_action_of_the_world_goes_through_the_wire_and_is_logged(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        started = len(s.agent.host.calls)             # шаги старта ходят к службе хоста сами
        await w.admin(s.world)
        w.at(s.world, T0 + timedelta(days=30))
        made = await w.profile(s.world, "Ann", 2)
        got = await w.claim(s.world, w.PERSON, made.invite.code)
        assert got.target == made.profile.id
        start = s.world.clock.now()
        await w.dates(s.world, made.profile.id, start, start + timedelta(days=365))
        s.agent.model.uptime = 7200
        got = await w.measure(s.world)
        acts = s.agent.log.acts
        assert {c.op for c in s.agent.host.calls[started:]} == {"host.metrics"}, s.agent.host.ops()
    assert got.uptime == 7200 and got.at == s.world.clock.moment()
    assert acts == [(f"telegram:{w.ADMIN}", "people.create", "ok"),
                    (f"telegram:{w.ADMIN}", "users.invite", "ok"),
                    (f"telegram:{w.PERSON}", "identity.claim", "ok"),
                    (f"telegram:{w.ADMIN}", "subscription.dates_put", "ok"),
                    (f"telegram:{w.ADMIN}", "health.measure", "ok")], acts


async def test_a_stand_of_one_role_names_the_release_of_the_stand_as_installed(tmp_path, monkeypatch, sockdir):
    """Эталоны называют установленную v1.2.3 — у стенда одной роли та же поставка, что у пары."""
    for sub in ("s", "g"):
        (tmp_path / sub).mkdir()
        (Path(sockdir) / sub).mkdir()
    async with stand(tmp_path / "s", monkeypatch, str(Path(sockdir) / "s")) as s:
        await w.admin(s.world)
        server = await s.world.wire(s.world.admin, updates_api.Api, "updates", "installed")
    async with world_gw.stand(tmp_path / "g", monkeypatch, str(Path(sockdir) / "g")) as g:
        gateway = g.agent.api("updates").installed()
    assert (server.version, gateway.version) == ("1.2.3", "1.2.3")


async def test_the_clock_of_the_world_does_not_go_back(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        w.at(s.world, T0 + timedelta(days=2))
        with pytest.raises(ValueError):
            w.at(s.world, T0 + timedelta(days=1))
        assert s.world.clock.now() == T0 + timedelta(days=2)


async def test_an_unprogrammed_host_operation_fails_with_its_name(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        assert "iface.restart" not in ANSWERS
        with pytest.raises(Unprogrammed) as caught:
            s.agent.api("peers").restart()
        assert any(c.op.startswith("iface.") or c.op.startswith("awg.") for c in s.agent.host.calls), \
            s.agent.host.ops()
        assert s.agent.host.ops()[-1] in str(caught.value)


def test_assemble_without_the_new_parameters_keeps_the_down_host_and_a_standing_clock(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch, "server")
    try:
        assert isinstance(rig.clock, FakeClock) and rig.clock.now() == T0
        with pytest.raises(HostRefused) as caught:
            rig.assembled.of("health").api.measure()
        assert caught.value.refusal.code == "unavailable" and caught.value.refusal.why == "connect"
    finally:
        rig.kernel.close()


def test_assemble_takes_the_host_and_the_clock_it_is_given(tmp_path, monkeypatch):
    clock = FakeClock(datetime(2026, 9, 1, 12, 0, tzinfo=T0.tzinfo))
    from tests5.kit.host import FakeHost
    host = FakeHost()
    rig = assemble(tmp_path, monkeypatch, "server", host=host, clock=clock)
    try:
        assert rig.clock is clock and not isinstance(host, HostClient)
        with pytest.raises(Unprogrammed):
            rig.assembled.of("health").api.measure()
        assert host.ops(), "служба хоста стенда не получила вызова"
    finally:
        rig.kernel.close()
