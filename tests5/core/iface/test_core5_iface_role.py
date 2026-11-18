"""`iface`: роль хоста решает, есть ли модели. Служба хоста шлюза моделей не ведёт: аплинк лежит в
том же каталоге конфигов под именем, неотличимым от имени интерфейса сервера, и правится файлом,
как прежде; на её старте файлы не пересобираются.

Цена ошибки: аплинк шлюза, принятый моделью сервера, — пересборка снимает `Table = off` и строки
политики, весь трафик шлюза уходит в туннель; его пиры (адрес второй стороны, весь интернет в
`AllowedIPs`) модели не по правилу — пересборка выбросила бы их, и шлюз без связи.
"""
from __future__ import annotations

import os

from tests5.core.iface import _make as mk

CONF = f"{mk.AWG_DIR}/awg0.conf"
UPLINK = ("[Interface]\nPrivateKey = {priv}\nAddress = 198.51.100.6/30\nTable = off\n"
          "PostUp = ip rule add fwmark 0x1 table 51820\n\n"
          "[Peer]\nPublicKey = {pub}\nAllowedIPs = 0.0.0.0/0\nEndpoint = 203.0.113.1:51820\n")


def _uplink(core_system):
    text = UPLINK.format(priv=mk.SERVER_PRIV, pub=mk.key(1))
    k = mk.server(core_system, text=text)
    return k, text


def test_the_start_of_a_gateway_leaves_its_uplink_config_as_it_is(core_system, core_gateway, core_as):
    _k, text = _uplink(core_system)
    core_as("agent").call("iface.heads")
    assert mk.conf(core_system) == text, "старт службы хоста шлюза пересобрал аплинк"
    assert not os.path.exists(core_system.path(f"{mk.CORE_STATE}/iface")), "у шлюза появилась модель интерфейса"


def test_a_gateway_reads_its_uplink_from_the_file(core_system, core_gateway, core_as):
    _uplink(core_system)
    agent = core_as("agent")
    [head] = agent.call("iface.heads")
    assert (head.name, head.table_off) == ("awg0", True), head
    assert agent.call("iface.addrs", iface="awg0") == ("198.51.100.6/30",)
    assert [p.pub for p in agent.call("iface.conf_peers", iface="awg0")] == [mk.key(1)]


def test_a_gateway_without_table_off_is_still_not_a_model(core_system, core_gateway, core_as):
    """Роль, а не строка конфига: аплинк, у которого `Table = off` стёрли руками, моделью не становится."""
    text = UPLINK.format(priv=mk.SERVER_PRIV, pub=mk.key(1)).replace("Table = off\n", "")
    mk.server(core_system, text=text)
    core_as("agent").call("iface.heads")
    assert mk.conf(core_system) == text
    assert not os.path.exists(core_system.path(f"{mk.CORE_STATE}/iface"))


def test_the_same_config_on_a_server_is_taken_into_its_model(core_system, core_as):
    """Тот же конфиг у службы хоста сервера — интерфейс сервера: модель принята, ручные строки сняты,
    пир не по правилу в модель не пошёл."""
    _uplink(core_system)
    core_as("agent").call("iface.heads")
    text = mk.conf(core_system)
    assert "PostUp" not in text and "Table" not in text, text
    assert os.path.exists(core_system.path(f"{mk.CORE_STATE}/iface/awg0.json"))
