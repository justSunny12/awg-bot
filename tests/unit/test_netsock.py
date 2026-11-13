"""Сокеты от службы хоста глазами процесса агента: фасад `infra/netsock` и его вызывающие —
сокеты кворума (`runtime/quorum`), слушатель гостевого канала в зоне
(`runtime/pairlink/guest`), проба аплинка шлюза в обходе Telegram (`gwvia/tgvia`).

Служба хоста — в том же процессе (`core_inproc`), её вход в пространство и привязка к
интерфейсу — подмены `core/os/netns` (вход — `make()` на месте, привязка — запись);
сокеты настоящие, на петле.

Цена ошибки: отказ службы хоста, ставший «сокета нет» без причины, — лидер без
ответчика или голосующий без зонда молча, разбор только по стенду; гостевой экземпляр,
дошедший до службы хоста хоста, — сокеты в пространствах самого хоста; слушатель гостевого
канала, который после отказа не повторяется, — шлюзы основы не достучатся до резерва до
перезапуска; отказ привязки ответчика, оставивший лидера без ответчика, — кворум теряет
лидера при живой сети; тот же отказ без строки журнала — подделанная проба с внешнего
интерфейса засчитана голосом, и никто об этом не знает.
"""
from __future__ import annotations

import asyncio
import errno
import logging
import socket
import types

import pytest

from awgbot.common import config
from awgbot.core.os import netns as core_netns
from awgbot.core.os.host import Done
from awgbot.core.zone import ops as Z
from awgbot.infra import netsock, rsvzone
from awgbot.runtime import quorum as rq
from awgbot.runtime.pairlink import guest as gch
from awgbot.util import netns as agent_netns

pytestmark = pytest.mark.unit


def _free_port(kind: int = socket.SOCK_DGRAM) -> int:
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def core(monkeypatch, core_inproc):
    """Служба хоста того же процесса: интерфейсы AWG `awg0` и `awgup`, вход — на месте, журнал путей и привязок."""
    rec = types.SimpleNamespace(paths=[], binds=[], refuse=None, local=core_inproc)

    def listen_in(path, make):
        rec.paths.append(path)
        if rec.refuse is not None:
            raise rec.refuse
        return make()

    def bind_device(sock, iface):
        rec.binds.append(iface)
    monkeypatch.setattr(core_netns, "listen_in", listen_in)
    monkeypatch.setattr(core_netns, "bind_device", bind_device)
    core_inproc.host.on(("awg", "show", "interfaces"), Done(0, "awg0 awgup\n", ""))
    return rec


# ── фасад ───────────────────────────────────────────────────────────────────

def test_the_facade_hands_a_ready_socket_opened_by_the_host_service(core):
    s = netsock.quo_probe("127.0.0.1")
    try:
        assert isinstance(s, socket.socket) and s.type == socket.SOCK_DGRAM and s.getsockname()[0] == "127.0.0.1"
        assert core.local.calls == ["net.socket"] and core.paths == [core_netns.path_of(Z.QUO_NS)]
    finally:
        s.close()


def test_a_refusal_is_an_os_error_with_the_code_and_the_word(core):
    core.refuse = core_netns.NetnsError("no_ns", errno.ENOENT)
    with pytest.raises(netsock.NetSockError) as e:
        netsock.guest_channel(_free_port(socket.SOCK_STREAM))
    assert isinstance(e.value, OSError)
    assert (e.value.code, e.value.why) == ("failed", "no_ns") and "no_ns" in str(e.value)


def test_a_value_off_the_contract_is_refused_before_the_host_service(core):
    with pytest.raises(netsock.NetSockError):
        netsock.uplink_dns("eth0;id")
    assert core.local.calls == [] and core.binds == []


def test_the_guest_instance_does_not_reach_the_host_service(core, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    with pytest.raises(netsock.NetSockError) as e:
        netsock.quo_probe("127.0.0.1")
    assert e.value.code == "denied" and core.local.calls == [] and core.paths == []


# ── ответчик кворума ────────────────────────────────────────────────────────

class _Svc:
    def __init__(self, plan):
        self.plan = plan

    def quorum_runtime_plan(self):
        return self.plan

    def quorum_tick(self):
        return []

    def quorum_probe_in(self, data, src):
        return b"REPLY"

    def quorum_reply_in(self, name, data):
        return []


async def _ask(port: int) -> list[bytes]:
    loop = asyncio.get_running_loop()
    got: list[bytes] = []
    done = asyncio.Event()

    class _P(asyncio.DatagramProtocol):
        def datagram_received(self, d, addr):
            got.append(d)
            done.set()
    tr, _ = await loop.create_datagram_endpoint(_P, local_addr=("127.0.0.1", 0))
    tr.sendto(b"x", ("127.0.0.1", port))
    try:
        await asyncio.wait_for(done.wait(), 3)
    finally:
        tr.close()
    return got


async def test_the_bound_responder_comes_from_the_host_service(core):
    port = _free_port()
    rt = rq.QuorumRuntime(_Svc({"responder": ("127.0.0.1", port), "probes": {}, "responder_if": "awg0"}),
                          lambda a: asyncio.sleep(0))
    try:
        await rt.tick()
        assert core.binds == ["awg0"] and "net.socket" in core.local.calls
        assert await _ask(port) == [b"REPLY"]
    finally:
        await rt.stop()


async def test_a_refused_binding_brings_the_responder_up_unbound_and_says_why(core, caplog):
    """Интерфейса AWG нет в ядре службы хоста — ответчик всё равно встаёт (без привязки, как
    при отказе привязки и прежде), а причина отказа — в журнале."""
    core.local.host.on(("awg", "show", "interfaces"), Done(0, "awgup\n", ""))
    port = _free_port()
    rt = rq.QuorumRuntime(_Svc({"responder": ("127.0.0.1", port), "probes": {}, "responder_if": "awg0"}),
                          lambda a: asyncio.sleep(0))
    try:
        with caplog.at_level(logging.WARNING, logger=rq.log.name):
            await rt.tick()
        assert core.binds == [] and await _ask(port) == [b"REPLY"], "отказ привязки оставил лидера без ответчика"
        said = [r for r in caplog.records if r.name == rq.log.name and r.levelno == logging.WARNING]
        assert len(said) == 1 and "no_iface" in said[0].getMessage(), [r.getMessage() for r in said]
    finally:
        await rt.stop()


async def test_a_gone_interface_says_the_failed_responder_rarely_not_every_tick(core, caplog):
    """Интерфейса нет ни у службы хоста, ни адреса на хосте — ответчик не встаёт, и это одна
    редкая строка отказа подъёма, как прежде, а не строка «без привязки» на каждом такте."""
    core.local.host.on(("awg", "show", "interfaces"), Done(0, "", ""))
    rt = rq.QuorumRuntime(_Svc({"responder": ("192.0.2.1", _free_port()), "probes": {}, "responder_if": "awg0"}),
                          lambda a: asyncio.sleep(0))
    try:
        with caplog.at_level(logging.WARNING, logger=rq.log.name):
            for _ in range(3):
                await rt.tick()
        said = [r for r in caplog.records if r.name == rq.log.name and r.levelno == logging.WARNING]
        assert rt._resp is None and len(said) == 1, [r.getMessage() for r in said]
    finally:
        await rt.stop()


async def test_a_busy_address_at_the_host_service_is_not_retried_unbound(core, caplog):
    """Адрес и порт отказали у службы хоста — откажут и без привязки: это отказ подъёма,
    одна строка журнала, ответчика нет до следующего такта."""
    busy = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    busy.bind(("127.0.0.1", 0))
    port = busy.getsockname()[1]
    rt = rq.QuorumRuntime(_Svc({"responder": ("127.0.0.1", port), "probes": {}, "responder_if": "awg0"}),
                          lambda a: asyncio.sleep(0))
    try:
        with caplog.at_level(logging.WARNING, logger=rq.log.name):
            await rt.tick()
        said = [r for r in caplog.records if r.name == rq.log.name and r.levelno == logging.WARNING]
        assert rt._resp is None and len(said) == 1 and "bind" in said[0].getMessage(), [r.getMessage() for r in said]
        busy.close()
        await rt.tick()
        assert rt._resp is not None and core.binds == ["awg0", "awg0"]
    finally:
        busy.close()
        await rt.stop()


async def test_a_probe_socket_refused_by_the_host_service_is_logged_with_its_word(core, caplog):
    core.refuse = core_netns.NetnsError("no_ns", errno.ENOENT)
    rt = rq.QuorumRuntime(_Svc({"responder": None,
                                "probes": {"awgqah": {"node_addr": "127.0.0.1", "resp": "127.0.0.1", "port": 9}}}),
                          lambda a: asyncio.sleep(0))
    try:
        with caplog.at_level(logging.INFO, logger=rq.log.name):
            await rt.tick()
        assert rt._probes == {} and any("awgqah" in r.getMessage() and "no_ns" in r.getMessage()
                                        for r in caplog.records), [r.getMessage() for r in caplog.records]
    finally:
        await rt.stop()


# ── слушатель гостевого канала ──────────────────────────────────────────────

def _zone_up(monkeypatch, up: bool = True) -> None:
    zone = agent_netns.path_of(rsvzone.ZONE)
    monkeypatch.setattr(agent_netns, "exists", lambda path: up and path == zone)


async def test_the_guest_channel_listens_on_a_socket_from_the_host_service(core, monkeypatch):
    _zone_up(monkeypatch)
    port = _free_port(socket.SOCK_STREAM)
    srv = gch.GuestChannelServer(types.SimpleNamespace(reserve_guest_links=lambda: {}), port)
    await srv.ensure()
    try:
        assert core.paths == [core_netns.path_of(Z.ZONE)], "слушатель не из гостевой зоны службы хоста"
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        assert await asyncio.wait_for(reader.read(), 3) == b"", "чужой адрес принят как сторона зоны"
        writer.close()
    finally:
        await srv.stop()


async def test_without_the_zone_the_host_service_is_not_asked(core, monkeypatch):
    _zone_up(monkeypatch, up=False)
    srv = gch.GuestChannelServer(types.SimpleNamespace(), _free_port(socket.SOCK_STREAM))
    await srv.ensure()
    assert srv._server is None and core.local.calls == [] and core.paths == []


async def test_a_refused_listener_is_logged_and_asked_again_on_the_next_ensure(core, monkeypatch, caplog):
    _zone_up(monkeypatch)
    port = _free_port(socket.SOCK_STREAM)
    svc = types.SimpleNamespace(reserve_paired=lambda: True,
                                reserve_guest_links=lambda: {"1": {"cidr": "169.254.80.0/30", "psk": "DUMMY"}})
    monkeypatch.setattr(gch, "_port", lambda: port)
    await gch.shutdown()
    core.refuse = core_netns.NetnsError("ns", errno.EPERM)
    try:
        with caplog.at_level(logging.INFO, logger=gch.log.name):
            got = await gch.ensure(svc)
        assert got is not None and got._server is None
        assert any("EPERM" in r.getMessage() for r in caplog.records if r.name == gch.log.name)
        core.refuse = None
        await gch.ensure(svc)
        assert got._server is not None and len(core.paths) == 2, "после отказа слушатель не попробован снова"
    finally:
        await gch.shutdown()


# ── проба аплинка шлюза ─────────────────────────────────────────────────────

@pytest.fixture()
def tgvia(monkeypatch):
    from awgbot.domain.gateway.reserve import tgvia as mod          # прежний путь ставит модулю соседей
    monkeypatch.setattr(mod, "_unbound_said", {})
    return mod


def test_the_uplink_probe_socket_is_bound_by_the_host_service(core, tgvia):
    tgvia._dns_probe("127.0.0.1", "awgup", timeout=0.2)
    assert core.binds == ["awgup"] and core.local.calls == ["net.socket"]


def test_a_refused_uplink_binding_still_probes_and_says_so_once(core, tgvia, caplog, monkeypatch):
    sent: list[tuple] = []

    class _Spy(socket.socket):
        def sendto(self, data, addr):
            sent.append(addr)
            return super().sendto(data, addr)
    monkeypatch.setattr(tgvia, "socket", types.SimpleNamespace(socket=_Spy, AF_INET=socket.AF_INET,
                                                               SOCK_DGRAM=socket.SOCK_DGRAM))
    with caplog.at_level(logging.INFO):
        tgvia._dns_probe("127.0.0.1", "awgnone", timeout=0.2)
        tgvia._dns_probe("127.0.0.1", "awgnone", timeout=0.2)
    assert sent == [("127.0.0.1", 53)] * 2, "отказ привязки отменил пробу"
    said = [r for r in caplog.records if "no_iface" in r.getMessage()]
    assert len(said) == 1, [r.getMessage() for r in caplog.records]


def test_the_guest_instance_is_refused_before_the_host_service_is_asked(monkeypatch):
    """Гость свои сокеты открывает сам в своей зоне: фасад ему отказывает, не взяв клиента службы хоста."""
    from awgbot.common import config
    from awgbot.infra import coreclient, netsock
    monkeypatch.setattr(config, "GUEST", True)
    asked: list[str] = []
    monkeypatch.setattr(coreclient, "net", lambda: asked.append("net"))
    for call in (lambda: netsock.quo_probe("169.254.88.2"), lambda: netsock.quo_responder("awg0", "169.254.88.1", 8789),
                 lambda: netsock.guest_channel(8787), lambda: netsock.uplink_dns("awgup")):
        with pytest.raises(netsock.NetSockError) as e:
            call()
        assert e.value.why == "guest"
    assert asked == []
