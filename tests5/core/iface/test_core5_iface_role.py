"""`iface`: роль хоста решает, есть ли модели. Служба хоста шлюза моделей не ведёт: аплинк лежит в
том же каталоге конфигов под именем, неотличимым от имени интерфейса сервера, и правится файлом,
как прежде; на её старте файлы не пересобираются. У сервера тот же конфиг, которого агент не
называл, — не интерфейс сервера: служба хоста его не трогает.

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
    core_as("agent").call("job.running")
    assert mk.conf(core_system) == text, "старт службы хоста шлюза пересобрал аплинк"
    assert not os.path.exists(core_system.path(f"{mk.CORE_STATE}/iface")), "у шлюза появилась модель интерфейса"


def test_a_gateway_has_no_reads_of_the_uplink_config(core_system, core_gateway, core_as):
    _uplink(core_system)
    agent = core_as("agent")
    # чтения конфига интерфейса сервера у службы хоста шлюза нет вовсе: аплинк ведут скрипты `link`
    for op, args in (("iface.heads", {}), ("iface.addrs", {"iface": "awg0"}), ("iface.conf_peers", {"iface": "awg0"})):
        assert agent.refused(op, **args).name == "unknown_op", op


def test_a_gateway_without_table_off_is_still_not_a_model(core_system, core_gateway, core_as):
    """Роль, а не строка конфига: аплинк, у которого `Table = off` стёрли руками, моделью не становится."""
    text = UPLINK.format(priv=mk.SERVER_PRIV, pub=mk.key(1)).replace("Table = off\n", "")
    mk.server(core_system, text=text)
    core_as("agent").call("job.running")
    assert mk.conf(core_system) == text
    assert not os.path.exists(core_system.path(f"{mk.CORE_STATE}/iface"))


def test_a_config_without_a_model_on_a_server_is_left_byte_for_byte(core_system, core_as):
    """Тот же конфиг у службы хоста сервера, которого агент не называл (туннель администратора хоста), — не
    интерфейс сервера: ни старт, ни `heads` его не принимают и не переписывают; открытое `heads` берёт из файла."""
    text = UPLINK.format(priv=mk.SERVER_PRIV, pub=mk.key(1)).replace("Table = off\n", "ListenPort = 51900\nTable = off\n")
    mk.server(core_system, text=text)
    [head] = core_as("agent").call("iface.heads")
    assert core_system.read(CONF) == text.encode(), "конфиг без модели переписан"
    assert not core_system.exists(f"{mk.CORE_STATE}/iface/awg0.json"), "конфиг без модели принят в модель"
    assert not core_system.exists(CONF + ".bak"), "рядом с конфигом без модели появилась прежняя копия"
    assert (head.name, head.port, head.table_off) == ("awg0", 51900, True), head
