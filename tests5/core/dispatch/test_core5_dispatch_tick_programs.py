"""Сколько программ запускает такт сверки сервера в покое: всё принятое стоит — таблица блокировок, файервол хоста,
таблица транзита, политика маршрутизации со слотами, адреса в туннеле, перехват DNS.

Такт идёт раз в минуту всю жизнь хоста, и запуски программ — почти весь его расход. Перечень назван поимённо: новая
программа на такте должна быть решением, а не случайностью.

Цена ошибки: лишний вопрос ядру — ещё полторы тысячи запусков в сутки на каждом сервере; пропавший — такт перестал
сверять ограждающий ресурс, и снесённое не вернётся.
"""
from __future__ import annotations

from collections import Counter

import pytest

from awgbot.core.fw.model import HostPut
from awgbot.core.route.model import LanEntry, LanPrefix
from tests5.core.dns._make import DEPLOYED_UNIT, INTERCEPT
from tests5.core.fw import _make as fw
from tests5.core.fw._ipt import Ipt
from tests5.core.route import _make as route
from tests5.core.route._make import MARK, T

DNS_TABLE = f"table {INTERCEPT} {{\n chain dns_intercept {{\n type nat hook prerouting priority -100; policy accept;\n }}\n}}\n"
QUESTIONS = Counter({
    "nft -j list set inet awg_bot_drop blocked4": 1,
    "nft -j list table inet awg_bot_guard": 1,
    "iptables -w 2 -t filter -S": 1,
    "nft -t -j list table inet awg_bot_route": 1,
    "ip -j rule show": 1,
    "ip -j -4 route show table all default": 1,
    "nft list tables": 1,
    "nft list table inet awg_bot_dns": 1,
})


@pytest.fixture()
def server(core_system, core_as, core_tick):
    """Сервер, на котором принято всё, что сверяет такт, и всё стоит."""
    nft, ip = route.host(core_system, links=("awggw1", "awggw2", "awggw3", "awggw4"))
    Ipt(core_system)
    agent = core_as("agent")
    agent.call("fw.drop_put", addrs=("198.51.100.7",), gen=1)
    assert agent.call("fw.host_put", spec=fw.SPEC) == HostPut(True)
    agent.call("route.dst_ensure", name="vpn_base")
    agent.call("route.rule_put", table=T, mark=MARK)
    agent.call("route.active_put", table=T, link="awggw1")
    for slot in (1, 2):
        agent.call("route.slot_put", table=T, slot=slot, link=f"awggw{slot}", via=None)
    agent.call("route.lanmap_put", entries=(LanEntry(1, "awggw1", "192.168.68.0/24", "10.241.68.0/24"),),
               space="10.240.0.0/12", prefixes=(LanPrefix(1, "10.241.0.0/16"),))
    core_system.file(DEPLOYED_UNIT, "[Unit]\nDescription=awg-bot routing\n")
    nft.load(DNS_TABLE)
    core_tick()                                 # первый такт снимает и наученное — чтением с элементами
    return nft, ip


def _tick(system, core_tick) -> Counter[str]:
    before = len(system.calls())
    core_tick()
    return Counter(" ".join(c.argv) for c in system.calls()[before:])


def test_a_tick_at_rest_asks_each_question_once(core_system, core_tick, server):
    nft, _ip = server
    changes = nft.changes()
    assert _tick(core_system, core_tick) == QUESTIONS
    assert nft.changes() == changes, "такт в покое правил ядро"


def test_more_slots_do_not_add_programs_to_the_tick(core_system, core_as, core_tick, server):
    for slot in (3, 4):
        core_as("agent").call("route.slot_put", table=T, slot=slot, link=f"awggw{slot}", via=None)
    assert _tick(core_system, core_tick) == QUESTIONS
