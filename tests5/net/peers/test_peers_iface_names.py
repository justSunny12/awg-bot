"""Имена интерфейсов чтениям устройств — без службы хоста; подсеть выдаче адреса — со службы хоста.

Цена ошибки: зависшая служба хоста стоит списку и карточке устройств, опросу трафика и сверке срок чтения на
каждый интерфейс; память отказа держит интерфейс без порта и подсеть из настроек после того, как служба хоста
ожила; новое устройство получает адрес из подсети настроек, а интерфейс живёт в другой.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.peers.serves import Peering
from awgbot.proto.errors import ApiError

from . import _make
from ._make import MAIN, PROBE_ADDR, Box

SETTINGS = {"app.network.subnet_cidr": "203.0.113.0/24", "app.network.subnet_prefix": "203.0.113"}
HOST_OPS = ("iface.params", "iface.addrs", "iface.psk", "iface.names", "iface.heads")


def _stand(tmp_path):
    return _make.peers_stand(tmp_path, Box(name=MAIN, addrs=("198.51.100.1/24", PROBE_ADDR)), settings=SETTINGS)


def test_names_for_device_reads_never_ask_the_host(tmp_path):
    st, ports = _stand(tmp_path)
    for op in HOST_OPS:
        ports.scene.refuse(op)
    assert st.api.iface_names() == [MAIN]
    assert [x.name for x in Peering(st.api).lanes()] == [MAIN]
    assert ports.scene.journal == [], "чтение имён интерфейсов спросило службу хоста"


def test_the_names_follow_the_order_of_ifaces(tmp_path):
    st, _ = _stand(tmp_path)
    assert st.api.iface_names() == [i.name for i in st.api.ifaces()]


def test_the_host_back_after_a_refusal_is_read_at_once(tmp_path):
    st, ports = _stand(tmp_path)
    ports.scene.refuse("iface.params")
    first = st.api.ifaces()[0]
    assert (first.port, first.subnet) == (None, "203.0.113.0/24")
    ports.scene.allow("iface.params")
    got = st.api.ifaces()[0]
    assert (got.port, got.subnet) == (51820, "198.51.100.0/24"), "ожившая служба хоста не прочитана"


def test_a_refused_read_is_logged_once_however_often_asked(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.agent.peers")
    st, ports = _stand(tmp_path)
    ports.scene.refuse("iface.params")
    for _ in range(3):
        st.api.ifaces()
    said = [r for r in caplog.records if r.name == "awgbot.agent.peers" and r.funcName == "iface"]
    assert len(ports.scene.calls("iface.params")) == 3, "отказ запомнен: ожившую службу хоста не спросят"
    assert len(said) == 1, "строка «параметры не прочитаны» — на каждое обращение"


def test_the_prefix_for_an_address_comes_from_the_host_then_from_settings(tmp_path):
    st, ports = _stand(tmp_path)
    port = Peering(st.api)
    assert port.prefix(MAIN) == "198.51.100", "подсеть выдаче адреса взята из настроек при живой службе хоста"
    st.clock.shift(seconds=3600)                         # память параметров истекла — спрашивается служба хоста
    ports.scene.refuse("iface.params")
    assert port.prefix(MAIN) == "203.0.113"
    with pytest.raises(ApiError) as e:
        port.prefix("awg9")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_iface")
