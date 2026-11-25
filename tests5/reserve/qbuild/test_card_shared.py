"""Карточка «голоса о моём боте»: общие сети голосующих — группы, срок перечитывания источников, сбои источников."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.serve_model import SHARED_EVERY_S
from awgbot.agent.reserve.res.model import SharedNet
from tests5.reserve.qbuild._units import codes, lines, make, watched


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def rig_of(peer_ip=None, **ext_ip):
    """Адреса: второй сервер и шлюзы (`a1="…"`)."""
    rig = make()
    rig.peer_ip = peer_ip
    rig.ext_ip = {int(node[1:]): ip for node, ip in ext_ip.items()}
    return rig


# ── группы ───────────────────────────────────────────────────────────────────
def test_the_other_server_and_a_gateway_in_one_net():
    """Цена ошибки: человек не узнаёт, что два голоса о его сервере зависят от одного провайдера."""
    rig = rig_of("198.51.100.7", a1="198.51.100.200", a2="203.0.113.9")
    assert rig.card.mine().shared == (SharedNet(nodes=("b", "a1"), net="198.51.100.0/24"),)


def test_two_gateways_in_one_net_and_the_server_elsewhere():
    rig = rig_of("192.0.2.7", a1="203.0.113.1", a2="203.0.113.254")
    assert rig.card.mine().shared == (SharedNet(nodes=("a1", "a2"), net="203.0.113.0/24"),)


def test_everyone_in_a_net_of_their_own():
    rig = rig_of("192.0.2.7", a1="198.51.100.1", a2="203.0.113.1")
    assert rig.card.mine().shared == ()


def test_three_nodes_in_one_net_make_one_group():
    rig = rig_of("198.51.100.7", a1="198.51.100.8", a2="198.51.100.9")
    assert rig.card.mine().shared == (SharedNet(nodes=("b", "a1", "a2"), net="198.51.100.0/24"),)


def test_two_groups_go_in_the_order_of_their_first_node():
    rig = rig_of("198.51.100.7", a1="203.0.113.1", a2="198.51.100.9", a3="203.0.113.3")
    rig.put(members=("a", "b", "a1", "a2", "a3"))
    assert rig.card.mine().shared == (SharedNet(nodes=("b", "a2"), net="198.51.100.0/24"),
                                      SharedNet(nodes=("a1", "a3"), net="203.0.113.0/24"))


def test_a_node_without_an_address_is_left_out():
    rig = rig_of(None, a1="203.0.113.1", a2="203.0.113.2")
    assert rig.card.mine().shared == (SharedNet(nodes=("a1", "a2"), net="203.0.113.0/24"),)
    rig = rig_of("203.0.113.7", a2="203.0.113.2")
    assert rig.card.mine().shared == (SharedNet(nodes=("b", "a2"), net="203.0.113.0/24"),)
    rig = rig_of("203.0.113.7")
    assert rig.card.mine().shared == ()


def test_away_the_addresses_are_the_same():
    rig = rig_of("198.51.100.7", a1="198.51.100.200")
    rig.away = True
    assert rig.card.mine().shared == (SharedNet(nodes=("b", "a1"), net="198.51.100.0/24"),)


# ── срок ─────────────────────────────────────────────────────────────────────
def test_the_sources_are_read_once_per_period():
    """Цена ошибки: каждое открытие карточки ходит за адресами всех линков."""
    rig = rig_of("198.51.100.7", a1="198.51.100.200")
    first = rig.card.mine().shared
    assert rig.asked() == (1, 2)
    rig.ext_ip[1] = "203.0.113.1"
    rig.clock.shift(seconds=SHARED_EVERY_S - 1)
    assert rig.card.mine().shared == first
    assert rig.asked() == (1, 2)
    rig.clock.shift(seconds=1)
    assert rig.card.mine().shared == ()
    assert rig.asked() == (2, 4)


def test_forget_makes_the_next_card_read_the_sources_at_once():
    rig = rig_of("198.51.100.7", a1="198.51.100.200")
    rig.card.mine()
    rig.card.forget()
    rig.card.mine()
    assert rig.asked() == (2, 4)


# ── сбои источников ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("source", ["peer_ip", "link"])
def test_a_failing_source_empties_the_list_and_keeps_the_card(caplog, source):
    """Цена ошибки: сбой чтения адреса роняет всю карточку голосов либо пишет строку на каждый пересчёт."""
    rig = rig_of("198.51.100.7", a1="198.51.100.200")
    rig.breaks(source)
    for _ in range(3):
        mine = rig.card.mine()
        assert mine is not None and mine.shared == () and mine.voters == 3
        rig.clock.shift(seconds=SHARED_EVERY_S)
    assert [a[1:] for a in lines(caplog, "shared_failed")] == [("RuntimeError",)]
    rig.mends(source)
    assert len(rig.card.mine().shared) == 1
    rig.breaks(source)
    rig.clock.shift(seconds=SHARED_EVERY_S)
    assert rig.card.mine().shared == ()
    assert len(lines(caplog, "shared_failed")) == 2
    assert set(codes(caplog)) == {"shared_failed"}


def test_a_failure_is_retried_only_after_the_period():
    rig = rig_of("198.51.100.7", a1="198.51.100.200")
    rig.breaks("peer_ip")
    rig.card.mine()
    rig.mends("peer_ip")
    rig.clock.shift(seconds=SHARED_EVERY_S - 1)
    assert rig.card.mine().shared == ()
    assert rig.asked()[0] == 1
    rig.clock.shift(seconds=1)
    assert len(rig.card.mine().shared) == 1
