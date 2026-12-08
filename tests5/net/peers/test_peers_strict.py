"""Строгое чтение интерфейсов администратору: факт службы хоста или её отказ — без подстановки настроек.

Цена ошибки: экран «сервер» показывает порт и подсеть из настроек как факт, когда служба хоста молчит.
"""
from __future__ import annotations

from awgbot.agent.peers import model as peers_model
from tests5.kit import refused

from . import _make


def test_a_refused_parameters_read_is_a_refusal_not_a_row_from_the_settings(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    ports.scene.refuse("iface.params", "failed", "read")
    e = refused(st.api.ifaces_strict)
    assert e.name == "unavailable" and e.data.get("via") == "core"


def test_a_read_strict_row_is_the_row_of_ifaces(tmp_path):
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), _make.moving_box(),
                                  settings={peers_model.SERVER_PORT.key: 51820})
    assert st.api.ifaces_strict() == st.api.ifaces()


def test_a_port_not_set_in_the_config_is_none_with_the_declared_port_kept(tmp_path):
    st, ports = _make.peers_stand(tmp_path, _make.main_box(port=None), settings={peers_model.SERVER_PORT.key: 51820})
    got = st.api.ifaces_strict()
    assert [(i.port, i.declared) for i in got] == [(None, 51820)]
