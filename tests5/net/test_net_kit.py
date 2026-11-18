"""Самопроверка обвязки тестов области «сеть сервера»: сверка правил, смена исхода службы хоста, замеры `loads`,
подставная служба хоста интерфейсов `Scene`, разбор ссылки `vpn://`.

Цена ошибки: обвязка, которая сама врёт, делает зелёными тесты модулей при сломанном теле — сверка правил не
видит лишней роли, замер «79,6 %» на деле 79,59 %, подставная служба хоста не пишет возвращённый пир в файл и
вторая сверка «возвращает» его снова.
"""
from __future__ import annotations

import base64
import json
import struct
import zlib

import pytest

from awgbot.agent.access.model import ADMINS, USERS, internal, rule
from awgbot.core.iface import api as iface_api
from awgbot.core.iface.model import Peer
from awgbot.core.host.model import Boot
from awgbot.proto.ops import act, read
from tests5.kit import FakeHost, Unprogrammed
from tests5.net._host import reset
from tests5.net._rules import Want, problems
from tests5.net.configs import _make as configs_make
from tests5.net.health import _make as health_make
from tests5.net.peers import _make as peers_make


class _Toy:
    @read
    @rule(USERS)
    def wide(self) -> int: ...

    @act
    @internal
    def inner(self) -> None: ...


def test_rules_check_sees_a_wider_role_a_kind_and_a_missing_operation():
    assert problems("toy", _Toy, {"wide": Want("read", USERS), "inner": Want("act")}) == []
    assert problems("toy", _Toy, {"wide": Want("read", ADMINS), "inner": Want("act")}), "лишняя роль не видна"
    assert problems("toy", _Toy, {"wide": Want("act", USERS), "inner": Want("act")}), "вид операции не сверен"
    assert problems("toy", _Toy, {"wide": Want("read", USERS)}), "лишняя операция договора не видна"
    assert problems("toy", _Toy, {"wide": Want("read", USERS, secret=True), "inner": Want("act")}), \
        "секрет ответа не сверен"


def test_reset_forgets_the_outcomes_of_one_host_operation():
    host = FakeHost().answer("host.boot", Boot(id="DUMMY-1", at="2026-01-15T12:00:00+03:00"))
    reset(host, "host.boot")
    from awgbot.core.host import api as host_api
    with pytest.raises(Unprogrammed):
        host.of("host", host_api.Api).boot()
    with pytest.raises(AttributeError):
        reset(host, "host.nothing")


def test_loads_are_exact_hundredths():
    a, b = health_make.loads(10, 79.6)
    assert b.cpu is not None and a.cpu is not None
    assert (b.cpu.busy - a.cpu.busy) * 10_000 // (b.cpu.total - a.cpu.total) == 7960
    assert b.ram_total is not None and b.ram_available is not None
    assert (b.ram_total - b.ram_available) * 10_000 // b.ram_total == 7960
    assert b.data is not None and b.data.used * 10_000 // b.data.total == 7960


def test_scene_keeps_file_kernel_and_journal_consistent():
    dev = peers_make.Dev(1, "10.8.1.2")
    scene = peers_make.Scene(FakeHost(), peers_make.main_box(), peers_make.moving_box(unreadable=True))
    side = scene.host.of("iface", iface_api.Api)
    assert side.conf_peers(peers_make.MAIN) == ()
    assert side.rebuild(peers_make.MAIN, (Peer(pub=dev.pub, psk=dev.psk, ips=("10.8.1.2/32",)),)) is True
    assert [p.pub for p in side.conf_peers(peers_make.MAIN)] == [dev.pub], "возвращённый пир не лёг в файл"
    assert [p.pub for p in side.show(peers_make.MAIN)] == [dev.pub], "возвращённый пир не лёг в ядро"
    assert side.allowed(peers_make.MAIN) == ("10.8.1.2/32",)
    assert side.peer_del(peers_make.MAIN, dev.pub) is True and side.conf_peers(peers_make.MAIN) == ()
    assert scene.writes() == ["iface.rebuild", "iface.peer_del"]
    with pytest.raises(Exception) as e:
        side.conf_peers(peers_make.MOVING)
    assert "read" in str(e.value), "нечитаемый конфиг не отказ чтения"
    scene.refuse("iface.rebuild", "failed", "exit")
    with pytest.raises(Exception):
        side.rebuild(peers_make.MAIN, ())
    scene.allow("iface.rebuild")
    assert side.rebuild(peers_make.MAIN, ()) is True


def test_ports_quarantine_refuses_a_device_address():
    dev = peers_make.Dev(1, "10.8.1.2")
    ports = peers_make.Ports(peers_make.Scene(FakeHost()), [dev])
    assert ports.devices.quarantine(peers_make.key(9), peers_make.SERVER_PSK, "10.8.1.2", "awg0") is None
    assert ports.devices.quarantine(peers_make.key(9), peers_make.SERVER_PSK, "10.8.1.99", "awg0") == 901


def test_decode_vpn_reads_the_application_form():
    doc = {"containers": [{"container": "amnezia-awg2", "awg": {"last_config": json.dumps({"config": "X = 1"})}}]}
    raw = json.dumps(doc).encode()
    body = struct.pack(">I", len(raw)) + zlib.compress(raw)
    link = "vpn://" + base64.urlsafe_b64encode(body).decode().rstrip("=")
    got, last, inner = configs_make.embedded(link)
    assert got == doc and inner == "X = 1"
    assert configs_make.lines("A = 1\n B =  2 \nC=\n", "B") == ["2"]
    with pytest.raises(AssertionError):
        configs_make.decode_vpn("https://example.org")
