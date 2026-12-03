"""Подсети пользователей и правило зондов при сверке: правило судится по значениям строк `Address` как записаны
(как прежняя установка), пир второй подсети пользователей годен, строка журнала о снятом чужом пире несёт начало
ключа и все значения.

Цена ошибки: смесь «адрес блока + IPv6, мусор или адрес без префикса» выключает правило — остаток прежней
установки пропадает из журнала, а при подсети пользователей снимается с тревогой; пир второй подсети снимается с
тревогой, хотя прежде вставал в карантин; снятый пир администратору не опознать.
"""
from __future__ import annotations

import ipaddress
import logging

import pytest

from awgbot.agent.peers.lanes import values
from awgbot.agent.peers.model import Back, Removed, Unknown
from awgbot.agent.peers.subnet import probes_apart
from awgbot.agent.peers.sweep import ADDRESS_CHARS

from . import _make
from ._make import MAIN, Box, Dev

FOREIGN = "evt_interface_foreign_peer_found"
_BLOCK = ipaddress.ip_network("169.254.88.0/24")


def _rule_before(lines: list[str]) -> bool:
    """Правило прежней установки буквально: подсети пользователей — значения вне блока, нет таких — все; правило
    действует, если ни одна из них блок не пересекает."""
    def probe(v: str) -> bool:
        try:
            a = ipaddress.ip_interface(v).ip
        except ValueError:
            return False
        return a.version == 4 and a in _BLOCK

    vals = [v.strip() for line in lines for v in line.split("#", 1)[0].split(",") if v.strip()]
    nets = [v for v in vals if not probe(v)] or vals
    for c in nets:
        try:
            net = ipaddress.ip_interface(c).network
        except ValueError:
            continue
        if net.version == 4 and net.overlaps(_BLOCK):
            return False
    return True


# (строки `Address`, действует ли правило) — последние шесть расходились с правилом по адресам после проверки формы
TABLE = [
    ([], True),
    (["10.8.1.1/24"], True),
    (["10.8.1.1/24", "169.254.88.1/26"], True),
    (["169.254.88.1/26"], False),
    (["169.254.88.1/26", "169.254.88.65/26"], False),
    (["169.254.0.1/16"], False),
    (["10.8.1.1/24", "169.254.0.1/16"], False),
    (["169.254.88.1/26", "169.254.0.1/16"], False),
    (["fd00::1/64"], True),
    (["10.8.1.1/24", "fd00::1/64"], True),
    (["169.254.88.1/26 # кворум", "10.8.1.1/24"], True),
    (["169.254.88.1", "169.254.0.1/16"], False),
    (["169.254.88.1/26", "169.254.88.0/16"], False),
    (["10.8.1.1/24", "junk"], True),
    (["169.254.0.1"], True),
    (["169.254.88.1/26", "fd00::1/64"], True),
    (["169.254.88.1/26", "junk"], True),
    (["169.254.88.1/26", "10.8.1.1"], True),
    (["169.254.88.1/26", "169.254.0.1"], True),
    (["169.254.88.5"], False),
    (["169.254.88.1/26, ::ffff:169.254.88.9/120"], True),
]


@pytest.mark.parametrize("lines,on", TABLE)
def test_the_probe_rule_follows_the_address_values_as_written(lines, on):
    assert _rule_before(lines) is on, "таблица разошлась с правилом прежней установки"
    assert probes_apart(values(lines)) is on


def _stranger(box: Box, n: int, *lines: str) -> str:
    pub = _make.key(n)
    box.file[pub] = tuple(lines)
    box.kernel.add(pub)
    return pub


def _lines(caplog, pub: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "awgbot.agent.peers" and pub[:8] in r.getMessage()]


@pytest.mark.parametrize("addrs", [("169.254.88.1/26", "fd00::1/64"), ("169.254.88.1/26", "10.8.1.1"),
                                   ("169.254.88.1/26", "junk")])
def test_a_probe_block_peer_is_left_by_the_values_as_written(tmp_path, caplog, addrs):
    box = Box(name=MAIN, addrs=addrs)
    pub = _stranger(box, 0x81, "169.254.88.7/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    got = st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == [] and got.removed == []
    assert len(_lines(caplog, pub)) == 1, "правило зондов судится не по значениям как записаны"


# ── пир второй подсети пользователей ─────────────────────────────────────────

def test_a_stranger_of_the_second_user_subnet_is_quarantined(tmp_path):
    box = Box(name=MAIN, addrs=("10.8.1.1/24", "10.9.0.1/24"))
    pub = _stranger(box, 0x82, "10.9.0.5/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.unknown == [Unknown(device=901, address="10.9.0.5", iface=MAIN)] and got.removed == []
    assert [c["peer"].pub for c in ports.scene.calls("iface.peer_put")] == [pub]
    assert st.events.kinds() == [(FOREIGN, "quarantined")]


def test_an_erased_device_of_the_second_user_subnet_is_returned(tmp_path):
    a = Dev(1, "10.9.0.7")
    box = Box(name=MAIN, addrs=("10.8.1.1/24", "10.9.0.1/24"))
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])
    got = st.api.sweep()
    assert got.back == [Back(device=1, name="dev1", iface=MAIN)]


def test_a_stranger_with_one_address_in_each_user_subnet_is_removed(tmp_path):
    box = Box(name=MAIN, addrs=("10.8.1.1/24", "10.9.0.1/24"))
    pub = _stranger(box, 0x83, "10.8.1.5/32", "10.9.0.5/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.removed == [Removed(pub=pub, iface=MAIN)] and got.unknown == []


# ── строка журнала о снятом чужом пире ───────────────────────────────────────

def test_the_removed_stranger_line_names_the_key_and_every_value(tmp_path, caplog):
    box = _make.main_box()
    lines = tuple(f"192.168.{i // 250}.{i % 250}/32" for i in range(40)) + ("x" * 500,)
    pub = _stranger(box, 0x84, *lines)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    st.api.sweep()
    assert st.events.kinds() == [(FOREIGN, "removed")]
    said = _lines(caplog, pub)
    assert len(said) == 1, "в строке о снятом пире нет начала ключа"
    assert all(v in said[0] for v in lines[:40]), "в строке журнала не все значения"
    assert "x" * (ADDRESS_CHARS - 1) + "…" in said[0] and "x" * ADDRESS_CHARS not in said[0]


def test_the_not_removed_stranger_line_names_the_key(tmp_path, caplog):
    box = _make.main_box()
    pub = _stranger(box, 0x85, "0.0.0.0/0")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    ports.scene.refuse("iface.peer_del", "failed", "exit")
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    st.api.sweep()
    assert st.events.kinds() == []
    said = _lines(caplog, pub)
    assert len(said) == 1 and "0.0.0.0/0" in said[0]
