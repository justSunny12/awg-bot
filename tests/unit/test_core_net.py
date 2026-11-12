"""core: модуль `net` (`core/net/`) — сокет по назначению дескриптором: в пространстве
зондов кворума, в гостевой зоне резерва и привязанный к интерфейсу AWG.

Хост — подставной (`FakeHost`: `awg show interfaces` — его ответ); вход в пространство
и привязка к интерфейсу — подмены функций `core/os/netns` (вход — вызов `make()` на
месте, привязка — запись): сам сокет настоящий, на петле, и приходит вызывающему
дескриптором через провод.

Цена ошибки: назначение, принявшее имя пространства, интерфейс или порт сверх своего, —
процесс агента без прав получает от root сокет в любом пространстве, на внешнем
интерфейсе хоста или на привилегированном порте; операция, открытая гостю, процессу
открытия резерва или терминалу, — то же для них; отказ привязки, проглоченный службой
хоста, — ответчик кворума слушает со всех интерфейсов, подделанная проба с внешнего
засчитывается голосом; «программа не ответила» о списке интерфейсов, принятое за
«интерфейса нет», — ложный отказ вместо отказа чтения; пространство службы хоста
другое, чем у скриптов зоны и зондов, — сокет в пустом пространстве, пробы в никуда.
"""
from __future__ import annotations

import errno
import os
import socket

import pytest

from awgbot.core.net import api as net_api
from awgbot.core.net import ops as N
from awgbot.core.net.model import PORT_FLOOR
from awgbot.core.os import netns
from awgbot.core.os.host import Done
from awgbot.core.zone import ops as Z
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.transport.inproc import InProc
from tests.corekit import FakeHost, core_over

pytestmark = pytest.mark.unit

IFACES = Done(0, "awg0 awgup\n", "")


def _free_port(kind: int = socket.SOCK_DGRAM) -> int:
    s = socket.socket(socket.AF_INET, kind)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _link(client: str = "agent", host: FakeHost | None = None) -> tuple[FakeHost, InProc]:
    host = host if host is not None else FakeHost()
    host.on(("awg", "show", "interfaces"), IFACES)
    link = InProc(core_over(host).dispatcher, client=client, part=client, via="core")
    link.hello()
    return host, link


def _net(client: str = "agent") -> tuple[FakeHost, net_api.Api]:
    host, link = _link(client)
    return host, remote(net_api.Api, "net", link)


@pytest.fixture()
def entered(monkeypatch):
    """Вход в пространство — журнал путей и `make()` на месте."""
    paths: list[str] = []

    def listen_in(path, make):
        paths.append(path)
        return make()
    monkeypatch.setattr(netns, "listen_in", listen_in)
    return paths


@pytest.fixture()
def bound(monkeypatch):
    """Привязка к интерфейсу — журнал (интерфейс, сокет к этому мигу ещё не привязан к адресу)."""
    seen: list[tuple[str, bool]] = []

    def bind_device(sock, iface):
        seen.append((iface, sock.getsockname()[1] == 0))
    monkeypatch.setattr(netns, "bind_device", bind_device)
    return seen


def _sock(fd: int) -> socket.socket:
    assert isinstance(fd, int) and fd >= 0, fd
    return socket.socket(fileno=fd)


# ── договор ─────────────────────────────────────────────────────────────────

def test_the_operation_is_a_read_answered_by_a_descriptor():
    from awgbot.proto.codec import MethodCodec
    op = ops_of(net_api.Api, "net")["socket"]
    assert kind_of(op) == "read"
    codec = MethodCodec(op, owner="net")
    assert codec.fd_result and codec.fd_params == ()


@pytest.mark.parametrize("client", ["guest", "open", "cli"])
def test_only_the_agent_class_reaches_the_operation(client, entered, bound):
    host, link = _link(client)
    with pytest.raises(RemoteError) as e:
        link.call("net.socket", {"purpose": "quo_probe", "addr": "127.0.0.1"})
    assert e.value.name == "unknown_op", e.value
    assert entered == [] and bound == [] and host.events == [], f"класс {client} получил сокет"


@pytest.mark.parametrize("params, path", [
    ({"purpose": "raw", "addr": "127.0.0.1"}, "$.purpose"),
    ({"purpose": "quo_probe", "addr": "127.0.0.1/32"}, "$.addr"),
    ({"purpose": "uplink_dns", "iface": "eth0;id"}, "$.iface"),
    ({"purpose": "guest_channel", "port": 0}, "$.port"),
    ({"purpose": "guest_channel", "port": 70000}, "$.port"),
    ({"purpose": "quo_probe", "addr": "127.0.0.1", "ns": "/proc/1/ns/net"}, "$.ns"),
])
def test_values_off_the_form_are_refused_before_anything_is_opened(params, path, entered, bound):
    host, link = _link()
    with pytest.raises(RemoteError) as e:
        link.call("net.socket", params)
    assert e.value.name == "invalid" and e.value.data.get("path") == path, e.value
    assert entered == [] and bound == [] and host.events == []


@pytest.mark.parametrize("purpose, kw, place, why", [
    ("quo_probe", {}, "addr", "missing"),
    ("quo_probe", {"addr": "127.0.0.1", "port": 5000}, "port", "extra"),
    ("quo_probe", {"addr": "127.0.0.1", "iface": "awg0"}, "iface", "extra"),
    ("quo_responder", {"addr": "127.0.0.1", "port": 5000}, "iface", "missing"),
    ("quo_responder", {"addr": "127.0.0.1", "iface": "awg0"}, "port", "missing"),
    ("quo_responder", {"port": 5000, "iface": "awg0"}, "addr", "missing"),
    ("guest_channel", {}, "port", "missing"),
    ("guest_channel", {"port": 5000, "addr": "127.0.0.1"}, "addr", "extra"),
    ("guest_channel", {"port": 5000, "iface": "awg0"}, "iface", "extra"),
    ("uplink_dns", {}, "iface", "missing"),
    ("uplink_dns", {"iface": "awg0", "addr": "127.0.0.1"}, "addr", "extra"),
    ("uplink_dns", {"iface": "awg0", "port": 5000}, "port", "extra"),
    ("guest_channel", {"port": PORT_FLOOR - 1}, "port", "privileged"),
    ("quo_responder", {"addr": "127.0.0.1", "port": 53, "iface": "awg0"}, "port", "privileged"),
])
def test_each_purpose_takes_exactly_what_it_asks(purpose, kw, place, why, entered, bound):
    host, net = _net()
    with pytest.raises(RemoteError) as e:
        net.socket(purpose, **kw)
    assert e.value.name == "invalid" and e.value.data == {"path": place, "why": why}, e.value
    assert entered == [] and bound == [] and host.commands() == []


# ── назначения ──────────────────────────────────────────────────────────────

def test_a_probe_socket_is_made_in_the_probe_space_on_its_address(entered, bound):
    host, net = _net()
    s = _sock(net.socket("quo_probe", addr="127.0.0.1"))
    try:
        assert entered == [netns.path_of(Z.QUO_NS)], "сокет зонда не в пространстве зондов модуля zone"
        assert bound == [] and host.commands() == [], "сокет зонда привязан к интерфейсу или спрошены интерфейсы"
        assert s.type == socket.SOCK_DGRAM and s.getsockname()[0] == "127.0.0.1" and s.getsockname()[1] != 0
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(2)
        s.sendto(b"P", rx.getsockname())                 # копия у службы хоста закрыта, сокет живёт у вызывающего
        assert rx.recvfrom(16) == (b"P", s.getsockname())
        rx.close()
    finally:
        s.close()


def test_the_guest_channel_listens_in_the_zone_on_all_its_addresses(entered, bound):
    _host, net = _net()
    port = _free_port(socket.SOCK_STREAM)
    s = _sock(net.socket("guest_channel", port=port))
    try:
        assert entered == [netns.path_of(Z.ZONE)], "слушатель не в гостевой зоне модуля zone"
        assert bound == []
        assert s.type == socket.SOCK_STREAM and s.getsockname() == ("0.0.0.0", port)
        assert s.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
        c = socket.create_connection(("127.0.0.1", port), timeout=2)   # слушает: соединение принято
        got, _ = s.accept()
        got.close()
        c.close()
    finally:
        s.close()


def test_the_responder_is_bound_to_the_awg_interface_before_its_address(entered, bound):
    host, net = _net()
    port = _free_port()
    s = _sock(net.socket("quo_responder", addr="127.0.0.1", port=port, iface="awg0"))
    try:
        assert bound == [("awg0", True)], f"привязка к интерфейсу не до адреса: {bound}"
        assert entered == [], "ответчик основы — в пространстве хоста"
        assert ("awg", "show", "interfaces") in host.commands()
        assert s.type == socket.SOCK_DGRAM and s.getsockname() == ("127.0.0.1", port)
    finally:
        s.close()


def test_the_uplink_probe_socket_is_bound_to_the_interface_and_to_no_address(entered, bound):
    _host, net = _net()
    s = _sock(net.socket("uplink_dns", iface="awgup"))
    try:
        assert bound == [("awgup", True)] and entered == []
        assert s.type == socket.SOCK_DGRAM and s.getsockname()[1] == 0, "проба аплинка привязана к адресу"
    finally:
        s.close()


# ── отказы ──────────────────────────────────────────────────────────────────

def test_an_interface_that_is_not_an_awg_one_is_refused_and_nothing_is_opened(entered, bound):
    _host, net = _net()
    with pytest.raises(RemoteError) as e:
        net.socket("uplink_dns", iface="eth0")
    assert e.value.name == "failed" and e.value.data == {"why": "no_iface"}, e.value
    assert bound == [] and entered == []


def test_an_unanswered_interface_list_is_a_failure_of_the_read_not_no_interface(entered, bound):
    """«Не узнать» о списке интерфейсов — отказ программы, а не «интерфейса нет»."""
    host = FakeHost()
    host, link = _link(host=host)
    host.on(("awg", "show", "interfaces"), Done(1, "", "Unable to access interface\n"))
    with pytest.raises(RemoteError) as e:
        remote(net_api.Api, "net", link).socket("uplink_dns", iface="awg0")
    assert e.value.name == "failed" and e.value.data.get("cmd") == "awg" and e.value.data.get("why") != "no_iface"
    assert bound == []


def test_a_refused_binding_is_a_named_failure_not_a_silent_socket(monkeypatch, entered):
    def bind_device(sock, iface):
        raise PermissionError(errno.EPERM, "нужен CAP_NET_RAW")
    monkeypatch.setattr(netns, "bind_device", bind_device)
    _host, net = _net()
    with pytest.raises(RemoteError) as e:
        net.socket("quo_responder", addr="127.0.0.1", port=_free_port(), iface="awg0")
    assert e.value.name == "failed" and e.value.data == {"why": "device", "os": "EPERM"}, e.value


def test_an_address_that_is_not_there_is_a_bind_failure(entered, bound):
    _host, net = _net()
    with pytest.raises(RemoteError) as e:
        net.socket("quo_probe", addr="192.0.2.1")
    assert e.value.name == "failed" and e.value.data == {"why": "bind", "os": "EADDRNOTAVAIL"}, e.value


@pytest.mark.parametrize("err, name, data", [
    (netns.NetnsError("no_ns", errno.ENOENT), "failed", {"why": "no_ns"}),
    (netns.NetnsError("ns", errno.EPERM), "failed", {"why": "ns", "os": "EPERM"}),
    (netns.NetnsError("netns"), "unavailable", {"why": "netns"}),
])
def test_a_space_that_cannot_be_entered_is_said_by_its_word(monkeypatch, err, name, data):
    def listen_in(path, make):
        raise err
    monkeypatch.setattr(netns, "listen_in", listen_in)
    _host, net = _net()
    with pytest.raises(RemoteError) as e:
        net.socket("guest_channel", port=_free_port(socket.SOCK_STREAM))
    assert e.value.name == name and e.value.data == data, e.value


def test_without_setns_on_the_host_there_is_no_entry_at_all(monkeypatch):
    monkeypatch.delattr(os, "setns", raising=False)
    with pytest.raises(netns.NetnsError) as e:
        netns.listen_in("/run/netns/x", lambda: None)
    assert e.value.why == "netns"


def test_space_names_off_the_form_do_not_build():
    for bad in ("", "../x", "a b", "-x"):
        with pytest.raises(ValueError):
            N.Net(FakeHost(), quo_ns=bad, zone_ns="awg-guest")
        with pytest.raises(ValueError):
            N.Net(FakeHost(), quo_ns="awg-quo", zone_ns=bad)


def test_the_spaces_are_registered_to_the_zone_and_read_by_net():
    from awgbot.proto import owners
    reg = owners.load()
    for name in (Z.QUO_NS, Z.ZONE):
        rec = reg.find("netns", name)
        assert rec is not None and rec.owner == "core.zone", name
        assert reg.may_touch("core.net", "netns", name), name
