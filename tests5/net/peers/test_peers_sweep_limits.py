"""Сверка пиров против службы хоста в рабочей форме: отказ пересборки за адрес пира — тот, что приходит через общий
перевод ядра (без `path`); тревога о снятом пире с сотнями адресов; пир блока зондов при подсети пользователей,
пересекающей блок.

Цена ошибки: отравленная пачка возврата в работе не возвращает ни одного пира, а сверка считает дело доведённым —
стёртые пиры настоящих устройств не вернутся никогда; тревога о чужом пире длиннее сообщения Telegram отвергается
и не доходит вовсе; пир с адресом пользователя внутри блока зондов живёт мимо учёта без тревоги.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from awgbot.agent.peers.model import Back, Removed, Unknown
from awgbot.agent.peers.sweep import ADDRESS_CHARS, ADDRESSES_KEPT
from awgbot.render import events

from . import _make
from ._make import MAIN, Box, Dev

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
    kept = fields["addresses"].split(", ")
    assert kept[:ADDRESSES_KEPT] == list(lines[:ADDRESSES_KEPT])
    assert kept[ADDRESSES_KEPT:] == [f"…+{300 - ADDRESSES_KEPT}"], "поле события не обрезано или без пометки"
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
    addresses = st.events.of(FOREIGN)[0].fields["addresses"]
    assert len(addresses) == ADDRESS_CHARS and addresses.endswith("…")


# ── пир блока зондов, когда подсеть пользователей блок пересекает ────────────

def test_a_probe_block_peer_inside_an_overlapping_user_subnet_is_quarantined(tmp_path):
    box = Box(name=MAIN, addrs=("169.254.0.1/16",))
    pub = _stranger(box, 0x73, "169.254.88.5/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.unknown == [Unknown(device=901, address="169.254.88.5", iface=MAIN)], "пир блока пропущен молча"
    assert [c["peer"].pub for c in ports.scene.calls("iface.peer_put")] == [pub]
    assert st.events.kinds() == [(FOREIGN, "quarantined")]


def test_a_probe_block_peer_outside_the_first_subnet_is_removed_when_another_overlaps(tmp_path):
    box = Box(name=MAIN, addrs=("10.8.1.1/24", "169.254.0.1/16"))
    pub = _stranger(box, 0x74, "169.254.88.5/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert got.removed == [Removed(pub=pub, iface=MAIN)], "пир блока пропущен, хотя подсеть пользователей его пересекает"
    assert pub not in box.file and st.events.kinds() == [(FOREIGN, "removed")]


def test_a_probe_block_peer_is_still_left_alone_when_the_rule_holds(tmp_path):
    box = _make.main_box()
    _stranger(box, 0x75, "169.254.88.7/32")
    st, ports = _make.peers_stand(tmp_path, box, devices=[])
    got = st.api.sweep()
    assert ports.scene.writes() == [] and st.events.kinds() == []
    assert got.removed == [] and got.unknown == []
