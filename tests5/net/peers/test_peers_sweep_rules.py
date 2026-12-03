"""Правила сверки чужих пиров и возврата: снятие чужого — с тревогой, карантин — по единственному `/32` подсети,
зонды и пир без `AllowedIPs` не трогаются, пир только с IPv6 — чужой, повтор по одному — только за адрес пира,
подсеть — раз на интерфейс, её нет — без повтора, не прочитана — интерфейс ждёт, несказанное — без паузы.

Цена ошибки: чужой доступ снимается молча, и администратор не узнаёт о вмешательстве; пир, которого служба хоста
приняла бы в карантин, теряется вместе со следом; остаток прежней установки снимается с тревогой о чужом; пир с
одними адресами IPv6 работает мимо учёта; зависшая служба хоста держит долгую задачу пересборкой на каждое
устройство; сверка без подсети крутится вечно или возвращает пиры, которые служба хоста не примет; тревога о
сделанном ждёт паузы до десяти минут.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers.model import Back, Unknown
from awgbot.proto.errors import HostRefusal

from . import _make
from ._make import MAIN, PROBE_ADDR, Box, Dev

EDITED, FOREIGN = "evt_interface_config_edited", "evt_interface_foreign_peer_found"


def _stranger(box, n: int, *lines: str) -> str:
    pub = _make.key(n)
    box.file[pub] = tuple(lines)
    box.kernel.add(pub)
    return pub


# ── снятие чужого — с тревогой ───────────────────────────────────────────────

def test_a_removed_stranger_raises_its_own_alarm_with_the_addresses_as_written(tmp_path):
    box = _make.main_box()
    pub = _stranger(box, 0x60, "192.168.50.7/32", "0.0.0.0/0")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    st.api.sweep()
    assert [c["pub"] for c in ports.scene.calls("iface.peer_del")] == [pub]
    assert st.events.kinds() == [(FOREIGN, "removed")], "чужой пир снят молча"
    assert st.events.of(FOREIGN)[0].fields == {"addresses": "192.168.50.7/32, 0.0.0.0/0", "iface": MAIN,
                                                 "more": 0}


def test_a_refused_removal_says_nothing_and_is_said_once_it_is_done(tmp_path):
    box = _make.main_box()
    _stranger(box, 0x61, "192.168.50.7/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    ports.scene.refuse("iface.peer_del", "failed", "exit")
    st.api.sweep()
    assert st.events.kinds() == [], "тревога о снятии, которого не было"
    ports.scene.allow("iface.peer_del")
    st.api.sweep()
    st.api.sweep()
    assert st.events.kinds() == [(FOREIGN, "removed")]


# ── карантин — по единственному /32 подсети ──────────────────────────────────

@pytest.mark.parametrize(("lines", "address"), [
    (("169.254.88.11/32", "10.8.1.90/32"), "10.8.1.90"),
    (("10.8.1.77/32", "10.0.0.0/8"), "10.8.1.77"),
    (("192.168.50.7/32", "10.8.1.78/32"), "10.8.1.78"),
])
def test_a_stranger_with_one_subnet_host_among_others_is_quarantined_with_it(tmp_path, lines, address):
    box = _make.main_box()
    pub = _stranger(box, 0x62, *lines)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.unknown == [Unknown(device=901, address=address, iface=MAIN)], "пир с одним /32 подсети снят"
    assert [(c["peer"].pub, c["peer"].ips) for c in ports.scene.calls("iface.peer_put")] == [(pub, (f"{address}/32",))]
    assert ports.scene.calls("iface.peer_del") == [] and st.events.kinds() == [(FOREIGN, "quarantined")]


def test_a_stranger_with_two_subnet_hosts_is_removed(tmp_path):
    box = _make.main_box()
    pub = _stranger(box, 0x63, "10.8.1.77/32", "10.8.1.78/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    st.api.sweep()
    assert ports.scene.calls("devices.quarantine") == [], "из двух адресов подсети выбран один наугад"
    assert [c["pub"] for c in ports.scene.calls("iface.peer_del")] == [pub]
    assert st.events.kinds() == [(FOREIGN, "removed")]


# ── зонды, пир без AllowedIPs, пир только с IPv6 ─────────────────────────────

@pytest.mark.parametrize("lines", [("169.254.88.7/32",), ("169.254.88.7/32", "169.254.88.64/26")])
def test_a_probe_block_peer_is_left_alone_with_one_line_per_key(tmp_path, caplog, lines):
    box = _make.main_box()
    pub = _stranger(box, 0x64, *lines)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    st.api.sweep()
    st.api.sweep()
    assert ports.scene.writes() == [], "пир блока зондов тронут"
    assert st.events.kinds() == [], "о пире блока зондов — тревога"
    said = [r for r in caplog.records if r.name == "awgbot.agent.peers" and pub[:8] in r.getMessage()]
    assert [r.levelno for r in said] == [logging.INFO], f"строк о пире блока зондов: {len(said)}"


def test_an_ipv6_only_stranger_is_removed_with_the_alarm(tmp_path):
    box = _make.main_box()
    pub = _stranger(box, 0x65, "fd00::5/128")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    st.api.sweep()
    assert [c["pub"] for c in ports.scene.calls("iface.peer_del")] == [pub], "пир с одними IPv6 невидим сверке"
    assert st.events.kinds() == [(FOREIGN, "removed")]
    assert st.events.of(FOREIGN)[0].fields["addresses"] == "fd00::5/128"


def test_a_peer_without_allowed_ips_is_left_alone(tmp_path):
    box = _make.main_box()
    _stranger(box, 0x66)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == []


# ── повтор по одному — только за адрес пира ──────────────────────────────────

def test_a_batch_refused_for_another_reason_is_not_retried_peer_by_peer(tmp_path):
    a, b = Dev(1, "10.8.1.2"), Dev(2, "10.8.1.3")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a, b])
    ports.scene.refuse("iface.rebuild", "invalid", "unknown")
    st.api.sweep()
    assert len(ports.scene.calls("iface.rebuild")) == 1, "отказ не о пире повторён по одному"


def test_a_refusal_of_another_kind_stops_the_one_by_one_retry_and_the_sweep_is_repeated(tmp_path):
    a, b, c = Dev(1, "10.8.1.2"), Dev(2, "10.8.1.3"), Dev(3, "10.8.1.4")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a, b, c])
    ports.scene.bad.add(b.pub)
    check, seen = ports.scene._check, [0]

    def once_down(box, op, peers):
        if op == "iface.rebuild":
            seen[0] += 1
            if seen[0] == 2:
                raise HostRefused(HostRefusal(op=op, code="failed", why="exit", detail="DUMMY", path=""))
        return check(box, op, peers)
    ports.scene._check = once_down
    got = st.api.sweep()
    assert len(ports.scene.calls("iface.rebuild")) == 2, "после отказа не о пире повтор по одному шёл дальше"
    assert got.back == []
    _make.watch(st, ports, ("DUMMY-r1", False, True))
    assert [e.fields["count"] for e in st.events.of(EDITED)] == [2], "недоведённый возврат не повторён"


# ── подсеть: раз на интерфейс, нет — без повтора, не прочитана — ждать ───────

def test_the_subnet_is_read_once_per_interface_per_sweep(tmp_path):
    a = Dev(1, "10.8.1.2")
    box = _make.main_box()
    _stranger(box, 0x67, "10.8.1.77/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    before = len(ports.scene.calls("iface.addrs"))
    got = st.api.sweep()
    assert got.back and got.unknown
    assert len(ports.scene.calls("iface.addrs")) - before == 1, "подсеть прочитана не один раз"


def test_an_interface_without_a_user_subnet_is_logged_once_and_not_retried(tmp_path, caplog):
    a = Dev(1, "10.8.1.2")
    box = Box(name=MAIN, addrs=(PROBE_ADDR,))
    _stranger(box, 0x68, "10.8.1.77/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    caplog.set_level(logging.WARNING, logger="awgbot.agent.peers")
    _make.watch(st, ports, ("DUMMY-r1", True, False), *[("DUMMY-r1", False, True)] * 3)
    st.api.sweep()
    assert len(ports.scene.calls("iface.conf_peers")) == 2, "сверка без подсети пользователей повторяется сама"
    assert ports.scene.writes() == [] and st.events.kinds() == []
    said = [r for r in caplog.records if r.name == "awgbot.agent.peers" and r.levelno == logging.WARNING]
    assert len(said) == 1, f"строк о пропуске интерфейса: {len(said)}"


def test_an_unread_subnet_holds_the_return_too_until_the_next_sweep(tmp_path):
    a = Dev(1, "10.8.1.2")
    box = _make.main_box()
    _stranger(box, 0x69, "10.8.1.77/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    ports.scene.refuse("iface.addrs", "failed", "read")
    got = st.api.sweep()
    assert ports.scene.writes() == [] and got.back == [], "возврат без отбора по подсети"
    ports.scene.allow("iface.addrs")
    got = st.api.sweep()
    assert got.back == [Back(device=1, name="dev1", iface=MAIN)]
    assert [w for w in ports.scene.writes() if w != "devices.quarantine"] == ["iface.rebuild", "iface.peer_put"]


# ── несказанное — на следующем ответе, без паузы ─────────────────────────────

def test_an_unsaid_event_is_retried_on_the_next_answer_despite_the_pause(tmp_path, monkeypatch):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    ports.scene.refuse("iface.rebuild", "failed", "exit")
    emit, left = st.events.emit, [1]

    def flaky(kind, variant=..., *args, **kw):
        if variant == "restored" and left:
            left.pop()
            raise RuntimeError("DUMMY: транзакция не прошла")
        return emit(kind, variant, *args, **kw)
    monkeypatch.setattr(st.events, "emit", flaky)

    def edit():
        ports.scene.allow("iface.rebuild")
        return ("DUMMY-r2", True, True)
    quiet = ("DUMMY-r1", False, True)
    with pytest.raises(RuntimeError):
        _make.watch(st, ports, ("DUMMY-r1", True, False), quiet, quiet, quiet, edit)
    assert st.events.kinds() == []
    _make.watch(st, ports, ("DUMMY-r2", False, True))
    assert st.events.kinds() == [(EDITED, "restored")], "событие сделанного ждёт паузы повтора"
