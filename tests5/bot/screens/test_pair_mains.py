"""Стенд двух ролей: сервер и шлюз в одном стенде, канал линка в памяти через швы транспорта обеих сторон.

Цена ошибки: эталоны, которым нужен слот или сеанс канала (панель шлюза с ролью от сервера, главная
администратора со строкой доступа через шлюзы), проверяются по подставленному состоянию, а не по тому, что
сервер и шлюз сказали бы друг другу; канал стенда, который молча теряет строку или соединяет без слушателя,
даёт зелёный эталон там, где в работе связи нет; пара, чей пробел модели хоста проглотил поток сессии, зелёная
там, где шлюз в работе не подключился бы.
"""
from __future__ import annotations

import socket
import time

import pytest

from awgbot.agent.slots.channel import transport as srv_transport
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from tests5.bot._chat import BOT_ID
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_gw as GW
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit.bot import GW_TOKENS
from tests5.bot.screens.kit.pair import Bridge, pair
from tests5.bot.screens.kit.world_updates import Releases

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
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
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
        # бот шлюза — свой, с токеном: записан на номер слота до команды, команда несёт уже записанный
        bot = await w.wire(w.admin, slots_api.Api, "slots", "bot", slot)
        assert bot.token and not bot.off
        server_ok = [op for _actor, op, outcome in p.server.agent.log.acts if outcome == "ok"]
        assert server_ok.index("slots.join_bot_put") < server_ok.index("slots.join_issue"), server_ok


async def test_both_roles_name_the_release_of_the_stand_as_installed(tmp_path, monkeypatch, sockdir):
    async with pair(tmp_path, monkeypatch, sockdir) as p:
        await W.admin(p.server.world)
        w = p.server.world
        server = await w.wire(w.admin, updates_api.Api, "updates", "installed")
        gateway = p.gateway.agent.api("updates").installed()
    assert (server.version, gateway.version) == (VERSION, VERSION) == ("1.2.3", "1.2.3")


async def test_two_gateways_come_up_with_the_server_on_one_clock_each_with_its_socket_and_bot(
        tmp_path, monkeypatch, sockdir):
    async with pair(tmp_path, monkeypatch, sockdir, gateways=2, server_host="pi") as p:
        stands = p.stands()
        assert [s.bot.role for s in stands] == ["server", "gateway", "gateway"]
        assert p.gateway is p.gateways[0] and len(p.gateways) == 2
        assert all(s.world.clock is p.clock for s in stands)
        assert len({s.agent.path for s in stands}) == 3
        assert [s.bot.bot.id for s in stands] == [BOT_ID, *(int(t.split(":")[0]) for t in GW_TOKENS)]
        assert p.gateways[0].agent.model is not p.gateways[1].agent.model
        await W.admin(p.server.world)
        measured = await W.measure(p.server.world)
        with p.sessions():
            assert p.bridge.listening() == []
    assert measured.hostname == "pi"                     # имя сервера — заданное паре, не имя машины тестов


async def test_a_host_operation_without_an_answer_from_a_session_thread_fails_the_exit_of_the_pair(
        tmp_path, monkeypatch, sockdir):
    """Сессия шлюза глотает отказ службы хоста широким `except` и пробует снова — без сторожа пара была бы
    зелёной при пробеле модели."""
    with pytest.raises(AssertionError) as caught:
        async with pair(tmp_path, monkeypatch, sockdir) as p:
            host = p.gateway.agent.host
            host.reset("link.gw_link_get")                   # заведомо снятый ответ
            before = len(host.calls)
            with p.sessions():
                await WP.until("сессия шлюза спросила конфиг линка",
                               lambda: "link.gw_link_get" in [c.op for c in host.calls[before:]])
            assert p.unanswered() == {"gateway1": ["link.gw_link_get"]}
    assert "без ответа" in str(caught.value) and "link.gw_link_get" in str(caught.value)


async def _brought(p, gateway: int, slot: int) -> None:
    """Слот доведён с обеих сторон: сессия открыта не сопряжением, документ применён без ждущих решений, шлюз
    управляется администратором сервера."""
    w = p.server.world
    gw = p.gateways[gateway].agent
    assert gw.api("gw.join").progress().phase == "done"
    assert await w.wire(w.admin, slots_api.Api, "slots", "joins") == []
    channel = await w.wire(w.admin, slots_api.Api, "slots", "channel", slot)
    assert channel.online, channel
    state = gw.api("gw.channel").state()
    assert state.online and not state.joining, state
    cfg = await w.wire(w.admin, slots_api.Api, "slots", "cfg", slot)
    assert (cfg.due, cfg.failed, cfg.wait, cfg.declined) == ([], [], [], []), cfg
    assert cfg.gen_gateway == cfg.gen and cfg.applied_at is not None, cfg
    assert gw.api("gw.ask").questions() == []
    mine, theirs = p.server.agent.api("identity").admin(), gw.api("identity").admin()
    assert theirs is not None and mine is not None and theirs.chat is not None and mine.chat is not None
    assert (theirs.chat.provider, theirs.chat.subject) == (mine.chat.provider, mine.chat.subject), (theirs, mine)


async def test_pairing_brings_the_slot_to_done_on_both_sides(tmp_path, monkeypatch, sockdir):
    """Сопряжение до конца: смена ключей закреплена, первый документ применён, бот шлюза принят — без операций
    службы хоста, на которые модель не ответила (сторож на выходе из пары)."""
    async with pair(tmp_path, monkeypatch, sockdir, nets={"updates": Releases()}) as p:
        await WA.base(p.server.world)
        await WA.routing(p.server.world)
        with p.sessions():
            started = time.monotonic()
            slot = await WP.join(p)
            took = time.monotonic() - started
            await _brought(p, 0, slot)
            assert not p.gateway.agent.api("channels.telegram").adapter().waiting
            assert p.gateway.agent.model.join.adapter_token == GW_TOKENS[0]
    assert took < 20.0, f"сопряжение ждало настоящих сроков: {took:.1f} с"


async def test_two_gateways_each_bring_their_slot_to_done(tmp_path, monkeypatch, sockdir):
    async with pair(tmp_path, monkeypatch, sockdir, gateways=2, nets={"updates": Releases()}) as p:
        await WA.base(p.server.world)
        await WA.routing(p.server.world)
        with p.sessions():
            first = await WP.join(p, 0)
            second = await WP.join(p, 1)
            assert first != second
            await WP.settled(p, 0, first)          # второй слот меняет документ первого — он досылается
            await _brought(p, 0, first)
            await _brought(p, 1, second)
