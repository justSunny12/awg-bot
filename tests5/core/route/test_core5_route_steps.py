"""Транзит: отказ одной части такта не отменяет следующие и поднимается после них; отказ резолвера
на списках доменов называет шаг, программу и её вывод ошибок.

Цена ошибки: такт, вставший на первой отказавшей части, не возвращает снятый или правленый руками
конфиг списков резолвера, пока ядро отказывает таблице транзита; отказ без шага и хвоста вывода —
агенту нечего сказать администратору.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import DomainList
from awgbot.proto.errors import ApiError
from tests5.core.route import _make
from tests5.kit.core import outcome

LISTS = (DomainList("vpn_base", ("gosuslugi.ru",)),)


@pytest.fixture()
def k(core_system):
    nft, _ip = _make.host(core_system)
    return nft


def test_a_refused_part_of_the_tick_lets_the_later_parts_run_and_is_raised(core_system, core_as, core_built, k):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    core_system.file(_make.PINNED, "[Unit]\n")
    before = core_system.tree("/etc")
    assert agent.call("route.domains_put", lists=LISTS) is True
    (conf, text), = ((p, d) for p, d in _make.changed_files(before, core_system.tree("/etc")).items() if d is not None)
    core_system.file(conf, "# правлено руками\n")
    k.drop_table(_make.transit(k, "vpn_base"))
    k.fail("load", err="Error: Could not process rule: Operation not permitted\n")
    with pytest.raises(ApiError) as got:
        core_built.core.check()
    assert got.value.name == "failed", got.value
    assert core_system.read(conf) == text, "часть после отказавшей не отработала: конфиг списков не возвращён"


@pytest.mark.parametrize("out, err", [("noise from stdout\n", "dnsmasq: bad option at line 3\n"),
                                      ("dnsmasq: bad option at line 3\n", "")], ids=["errors", "only-stdout"])
def test_a_refused_check_of_the_lists_names_the_step_the_program_and_its_errors(core_system, core_as, k, out, err):
    agent = core_as("agent")
    agent.call("route.dst_ensure", name="vpn_base")
    core_system.program("dnsmasq", code=1, out=out, err=err, has=["--test"])
    got = agent.refused("route.domains_put", lists=LISTS)
    outcome.assert_refusal(got, "failed", "test", program="dnsmasq", code=1)
    assert "bad option" in got.data["detail"] and "noise" not in got.data["detail"], got.data
