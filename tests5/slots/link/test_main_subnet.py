"""Подсеть пользователей у линка слота: сборщик `SlotLink` берёт подсеть основного интерфейса; основного нет — поля
нет (скрипт тогда откажет, а не возьмёт чужую).
"""
from __future__ import annotations

from types import SimpleNamespace

from awgbot.agent.peers.model import Iface
from awgbot.agent.slots import _keylink

MAIN = Iface(name="awg0", role="main", subnet="10.8.1.0/24", port=51820, declared=None)
MOVING = Iface(name="awg1", role="moving", subnet="10.9.1.0/24", port=51821, declared=None)


def _ctx(ifaces):
    return SimpleNamespace(configs=SimpleNamespace(own_host=lambda: None, keepalive=lambda: "25-35"),
                           peers=SimpleNamespace(ifaces=lambda: list(ifaces)), parts=None)


def test_the_builder_names_the_subnet_of_the_main_interface():
    build = _keylink.slot_link
    assert build(_ctx([MOVING, MAIN]), 1, "awglink", 443, "10.99.99.0/30").client_subnet == "10.8.1.0/24"
    assert build(_ctx([MOVING]), 1, "awglink", 443, "10.99.99.0/30").client_subnet is None
