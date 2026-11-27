"""Подсеть пользователей у линка слота: оба сборщика `SlotLink` (линк слота и смена ключей) берут подсеть
основного интерфейса одной функцией; основного нет — поля нет (скрипт тогда откажет, а не возьмёт чужую).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.peers.model import Iface
from awgbot.agent.slots import _keylink
from awgbot.agent.slots.link import slotlink

MAIN = Iface(name="awg0", role="main", subnet="10.8.1.0/24", port=51820, declared=None)
MOVING = Iface(name="awg1", role="moving", subnet="10.9.1.0/24", port=51821, declared=None)


def _ctx(ifaces):
    return SimpleNamespace(configs=SimpleNamespace(own_host=lambda: None, keepalive=lambda: "25-35"),
                           peers=SimpleNamespace(ifaces=lambda: list(ifaces)), parts=None)


@pytest.mark.parametrize("build", [slotlink.slot_link, _keylink.slot_link])
def test_both_builders_name_the_subnet_of_the_main_interface(build):
    assert build(_ctx([MOVING, MAIN]), 1, "awglink", 443, "10.99.99.0/30").client_subnet == "10.8.1.0/24"
    assert build(_ctx([MOVING]), 1, "awglink", 443, "10.99.99.0/30").client_subnet is None
