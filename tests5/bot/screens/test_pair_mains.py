"""Стенд двух ролей: сервер и шлюз в одном стенде, канал линка в памяти через швы транспорта обеих сторон.

Цена ошибки: эталоны, которым нужен слот или сеанс канала (панель шлюза с ролью от сервера, главная
администратора со строкой доступа через шлюзы), проверяются по подставленному состоянию, а не по тому, что
сервер и шлюз сказали бы друг другу; канал стенда, который молча теряет строку или соединяет без слушателя,
даёт зелёный эталон там, где в работе связи нет.
"""
from __future__ import annotations

import socket
import time

import pytest

from awgbot.agent.slots.channel import transport as srv_transport
from awgbot.agent.slots import api as slots_api
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_gw as GW
from tests5.bot.screens.kit.pair import Bridge, pair

LINK_SRV = "10.9.0.1"                  # адрес сервера в /30 линка
LIMIT = 4096


def test_the_bridge_carries_lines_both_ways():
    bridge = Bridge()
    lis = bridge.listen(LINK_SRV, 8443)
    gw = bridge.connect(LINK_SRV, 8443, 1.0)
    srv = lis.accept(1.0)
    assert srv is not None and srv.local == LINK_SRV and srv.peer == "10.9.0.2"
    try:
        assert gw.write(b"hello\n", 1.0) and srv.readline(LIMIT, 1.0) == b"hello\n"
        assert srv.write(b"back\n", 1.0) and gw.readline(LIMIT, 1.0) == b"back\n"
        gw.close()
        assert srv.readline(LIMIT, 1.0) == b""                 # конец соединения виден второй стороне
    finally:
        srv.close()
        lis.close()
    assert bridge.dialed == [(LINK_SRV, 8443)]


def test_without_a_listener_the_gateway_gets_a_refusal_like_tcp():
    bridge = Bridge()
    with pytest.raises(OSError):
        bridge.connect(LINK_SRV, 8443, 1.0)
    lis = bridge.listen(LINK_SRV, 8443)
    with pytest.raises(OSError):
        bridge.listen(LINK_SRV, 8443)                           # адрес занят, как у TCP
    lis.close()
    assert bridge.listening() == []
    with pytest.raises(OSError):
        bridge.connect(LINK_SRV, 8443, 1.0)                     # снятый слушатель соединений не берёт


def test_a_closed_listener_wakes_its_waiting_accept():
    lis = Bridge().listen(LINK_SRV, 8443)
    lis.close()
    started = time.monotonic()
    assert lis.accept(30.0) is None and time.monotonic() - started < 5.0


def test_the_server_side_connection_is_the_seam_of_the_slot_listener():
    a, b = socket.socketpair()
    conn = srv_transport.SockConn(a, local=LINK_SRV, peer="10.9.0.2")
    try:
        assert isinstance(conn.local, str)
    finally:
        conn.close()
        b.close()


async def test_both_roles_come_up_on_one_clock_each_with_its_own_bot(tmp_path, monkeypatch, sockdir):
    async with pair(tmp_path, monkeypatch, sockdir) as p:
        assert (p.server.bot.role, p.gateway.bot.role) == ("server", "gateway")
        assert p.server.world.clock is p.gateway.world.clock is p.clock
        assert p.server.agent.path != p.gateway.agent.path
        await W.admin(p.server.world)
        await GW.admin(p.gateway.world)
        with p.sessions():
            # слотов нет: сервер не слушает ни одного линка, шлюзу не к кому соединяться
            assert p.bridge.listening() == []


async def test_a_slot_comes_only_from_pairing_through_both_agents(tmp_path, monkeypatch, sockdir):
    """Команда от администратора сервера, `gw.join.begin` от терминала шлюза, код сверки с хода сопряжения шлюза
    в `slots.join_code` — строка слота у сервера появляется только так."""
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": WP.Releases()}) as p:
        await WA.base(p.server.world)
        await WA.routing(p.server.world)
        await GW.admin(p.gateway.world)
        with p.sessions():
            slot = await WP.join(p)
        w = p.server.world
        slots = await w.wire(w.admin, slots_api.Api, "slots", "list")
        assert [s.id for s in slots] == [slot]
        acts = [(actor.split(":")[0], op) for actor, op, outcome in p.gateway.agent.log.acts if outcome == "ok"]
        assert ("cli", "gw.join.begin") in acts                       # команда пришла с терминала шлюза
