"""Прежний основной с финала переезда (роль `old`) в таблицу не идёт — ни имени, ни подсети: не интерфейс сервера, а
хвост к уборке; окно переезда — идёт, как основной. Порт прежнего держит перечень конфигов, пока его конфиг лежит под
своим именем; гашение уносит конфиг (`.conf.old`), и порт уходит из таблицы сам.

Цена ошибки: таблица держит правила для интерфейса, которого уже нет (или гасят), а подсеть прежнего остаётся
«своей туннельной» до снятия его строки.
"""
from __future__ import annotations

import pytest

from awgbot.agent.peers.model import Head, Iface

from ._make import MAIN, SUBNET, fw_stand, last_put, nets, off

OTHER, OTHER_SUBNET = "awg7", "10.8.7.0/24"


@pytest.mark.parametrize("role", ["old", "moving"])
def test_the_former_main_is_not_in_the_table_and_the_window_is(tmp_path, role):
    st, w = fw_stand(tmp_path, settings=off())
    other = Iface(name=OTHER, role=role, subnet=OTHER_SUBNET, port=None, declared=None)
    main = Iface(name=MAIN, role="main", subnet=SUBNET, port=51820, declared=None)
    w.peers.reset("ifaces").answer_with("ifaces", lambda: [main, other])
    st.api.sync()
    spec = last_put(w)
    inside = role != "old"
    assert (OTHER in spec.tunnel_ifs) is inside, spec.tunnel_ifs
    assert (nets([OTHER_SUBNET]) <= nets(spec.tunnel_nets4)) is inside, spec.tunnel_nets4
    assert MAIN in spec.tunnel_ifs and nets([SUBNET]) <= nets(spec.tunnel_nets4)


@pytest.mark.parametrize("listed", [True, False], ids=["config_lies", "config_renamed"])
def test_the_port_of_the_former_main_follows_its_config(tmp_path, listed):
    st, w = fw_stand(tmp_path, settings=off())
    old = Iface(name=OTHER, role="old", subnet=OTHER_SUBNET, port=None, declared=None)
    head = Head(name=OTHER, port=51807, table_off=False, joining=False, addrs=("10.8.7.1/24",))
    stand_ifaces, stand_heads = w._ifaces, w._heads
    w.peers.reset("ifaces").answer_with("ifaces", lambda: stand_ifaces() + [old])
    w.peers.reset("heads").answer_with("heads", lambda: stand_heads() + ([head] if listed else []))
    st.api.sync()
    udp = {int(p) for p in last_put(w).udp_ports}
    assert (51807 in udp) is listed, udp
    assert 51820 in udp
