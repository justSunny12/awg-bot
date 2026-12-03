"""Сверка пиров против службы хоста в рабочей форме: отказ пересборки за адрес пира — тот, что приходит через общий
перевод ядра (без `path`); тревога о снятом пире с сотнями адресов и с значением, похожим на число не вошедших; пир
блока зондов при подсети пользователей, пересекающей блок, без подсети пользователей и при непрочитанных адресах.

Цена ошибки: отравленная пачка возврата в работе не возвращает ни одного пира, а сверка считает дело доведённым —
стёртые пиры настоящих устройств не вернутся никогда; тревога о чужом пире длиннее сообщения Telegram отвергается
и не доходит вовсе; значение пира, принятое за число, искажает тревогу; пир с адресом пользователя внутри блока
зондов живёт мимо учёта без тревоги; остаток прежней установки на интерфейсе без подсети или с непрочитанными
адресами пропадает из журнала.
"""
from __future__ import annotations

import logging
from datetime import timedelta, timezone

import pytest

from awgbot.agent.peers.model import Back, Removed, Unknown
from awgbot.agent.peers.sweep import ADDRESS_CHARS, ADDRESSES_KEPT
from awgbot.render import events

from . import _make
from ._make import MAIN, PROBE_ADDR, Box, Dev

EDITED, FOREIGN = "evt_interface_config_edited", "evt_interface_foreign_peer_found"
TZ = timezone(timedelta(hours=3))


def _stranger(box: Box, n: int, *lines: str) -> str:
    pub = _make.key(n)
    box.file[pub] = tuple(lines)
    box.kernel.add(pub)
    return pub


# ── отказ пересборки в рабочей форме ─────────────────────────────────────────

def test_the_translated_refusal_of_a_bad_peer_still_returns_the_rest_one_by_one(tmp_path):
    assert _make.refused("iface.rebuild", "invalid", "ips", path="back").refusal.path == "", \
        "подставная служба хоста отдаёт отказ не в той форме, что в работе"
    a, b, c = Dev(1, "10.8.1.2"), Dev(2, "10.8.1.3"), Dev(3, "10.8.1.4")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a, b, c])
    ports.scene.bad.add(b.pub)
    got = st.api.sweep()
    assert got.back == [Back(device=1, name="dev1", iface=MAIN), Back(device=3, name="dev3", iface=MAIN)], \
        "отказ пачки за адрес пира не повторён по одному"
    assert [[p.pub for p in x["back"]] for x in ports.scene.calls("iface.rebuild")] == \
        [[a.pub, b.pub, c.pub], [a.pub], [b.pub], [c.pub]]
    assert [e.fields["count"] for e in st.events.of(EDITED)] == [2]


# ── тревога о снятом пире не длиннее сообщения ───────────────────────────────

def test_a_removed_stranger_with_hundreds_of_addresses_fits_one_message(tmp_path):
    box = _make.main_box()
    lines = tuple(f"192.168.{i // 250}.{i % 250}/32" for i in range(300))
    assert len(", ".join(lines)) > 4096
    pub = _stranger(box, 0x71, *lines)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.removed == [Removed(pub=pub, iface=MAIN)] and got.unknown == [] and got.taken == []
    fields = st.events.of(FOREIGN)[0].fields
    assert fields["addresses"].split(", ") == list(lines[:ADDRESSES_KEPT]), "поле события не обрезано"
    assert fields["more"] == 300 - ADDRESSES_KEPT, "не сказано полем, сколько адресов не вошло"
    tmpl = events.find(FOREIGN, "removed", "admin")
    assert tmpl is not None
    text = tmpl.marked(fields, TZ)
    assert len(text) <= 4096
    assert lines[0] in text and lines[ADDRESSES_KEPT] not in text
    assert "и ещё 292" in text, "не сказано, сколько адресов не показано"


def test_a_removed_stranger_with_a_huge_junk_value_has_it_clipped(tmp_path):
    box = _make.main_box()
    _stranger(box, 0x72, "x" * 5000)
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    st.api.sweep()
    assert st.events.kinds() == [(FOREIGN, "removed")]
    fields = st.events.of(FOREIGN)[0].fields
    assert len(fields["addresses"]) == ADDRESS_CHARS and fields["addresses"].endswith("…")
    assert fields["more"] == 0


def test_a_value_like_a_count_goes_into_the_alarm_as_written(tmp_path):
    box = _make.main_box()
    pub = _stranger(box, 0x76, "10.8.1.0/24", "…+5")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.removed == [Removed(pub=pub, iface=MAIN)]
    fields = st.events.of(FOREIGN)[0].fields
    assert (fields["addresses"], fields["more"]) == ("10.8.1.0/24, …+5", 0)
    tmpl = events.find(FOREIGN, "removed", "admin")
    assert tmpl is not None
    text = tmpl.marked(fields, TZ)
    assert "10.8.1.0/24, …+5" in text and "и ещё" not in text, "значение пира принято за число не вошедших"


# ── пир блока зондов, когда подсеть пользователей блок пересекает ────────────

def test_a_probe_block_peer_inside_an_overlapping_user_subnet_is_quarantined(tmp_path):
    box = Box(name=MAIN, addrs=("169.254.0.1/16",))
    pub = _stranger(box, 0x73, "169.254.88.5/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.unknown == [Unknown(device=901, address="169.254.88.5", iface=MAIN)], "пир блока пропущен молча"
    assert [c["peer"].pub for c in ports.scene.calls("iface.peer_put")] == [pub]
    assert st.events.kinds() == [(FOREIGN, "quarantined")]


def test_a_probe_block_peer_inside_the_second_subnet_is_quarantined_when_it_overlaps(tmp_path):
    box = Box(name=MAIN, addrs=("10.8.1.1/24", "169.254.0.1/16"))
    pub = _stranger(box, 0x74, "169.254.88.5/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.unknown == [Unknown(device=901, address="169.254.88.5", iface=MAIN)], \
        "пир блока во второй подсети пользователей не встал в карантин"
    assert got.removed == [] and st.events.kinds() == [(FOREIGN, "quarantined")]


def test_a_probe_block_peer_is_still_left_alone_when_the_rule_holds(tmp_path):
    box = _make.main_box()
    _stranger(box, 0x75, "169.254.88.7/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == []
    assert got.removed == [] and got.unknown == []


# ── пир блока зондов, когда подсети пользователей нет или адреса не прочитаны ─

def _probe_lines(caplog, pub: str) -> list[int]:
    return [r.levelno for r in caplog.records if r.name == "awgbot.agent.peers" and pub[:8] in r.getMessage()]


@pytest.mark.parametrize("addrs", [(), ("fd00::1/64",)])
def test_a_probe_block_peer_is_logged_and_left_when_no_address_is_outside_the_block(tmp_path, caplog, addrs):
    box = Box(name=MAIN, addrs=addrs)
    pub = _stranger(box, 0x77, "169.254.88.7/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    got = st.api.sweep()
    st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == [] and got.removed == []
    assert _probe_lines(caplog, pub) == [logging.INFO], "о пире блока зондов без подсети пользователей — не одна строка"


def test_a_probe_block_peer_gets_no_probe_line_when_all_interface_addresses_are_in_the_block(tmp_path, caplog):
    box = Box(name=MAIN, addrs=(PROBE_ADDR,))
    pub = _stranger(box, 0x78, "169.254.88.7/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == []
    assert _probe_lines(caplog, pub) == [], "правило зондов действует, хотя подсеть интерфейса — сам блок"


def test_a_probe_block_peer_is_logged_and_left_while_the_addresses_are_unread(tmp_path, caplog):
    box = _make.main_box()
    pub = _stranger(box, 0x79, "169.254.88.7/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    ports.scene.refuse("iface.addrs", "failed", "read")
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == []
    assert _probe_lines(caplog, pub) == [logging.INFO], "о пире блока при непрочитанных адресах — нет строки"
    ports.scene.allow("iface.addrs")
    st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == []
    assert _probe_lines(caplog, pub) == [logging.INFO], "строка о пире блока повторена"


def test_a_probe_block_peer_seen_while_unread_is_still_judged_once_the_addresses_overlap(tmp_path):
    box = Box(name=MAIN, addrs=("169.254.0.1/16",))
    pub = _stranger(box, 0x7A, "169.254.88.5/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    ports.scene.refuse("iface.addrs", "failed", "read")
    st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == []
    ports.scene.allow("iface.addrs")
    got = st.api.sweep()
    assert got.unknown == [Unknown(device=901, address="169.254.88.5", iface=MAIN)], "пир блока пропущен насовсем"
    assert [c["peer"].pub for c in ports.scene.calls("iface.peer_put")] == [pub]
