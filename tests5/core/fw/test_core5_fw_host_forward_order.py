"""Место разрешений пересылки в чужой цепочке `filter FORWARD`: при любом чужом запрете — политике
DROP или безусловном DROP/REJECT, прямо или переходом в цепочку, где он есть, — наши строки стоят
блоком в самом начале цепочки; стоящие ниже чужих переставляются наверх, снятием по спецификации.
Запрета нет — новых нет и стоящие не трогаются; строки подсети, которой нет в таблице защиты,
снимаются при любом удачном чтении.

Цена ошибки: строка ниже чужого отказа не действует — у пользователей нет интернета, хотя она
стоит; снятие по номеру после сдвига цепочки снимает чужое правило; разрешение без запрета —
правка чужой цепочки без нужды; снятие при пропавшем запрете — посреди перезапуска чужого
файервола пользователи на минуту без интернета; строки прежней подсети копятся на каждом переезде.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.core.fw.host.forward import parse

from tests5.core.fw import _make
from tests5.core.fw._ipt import Ipt
from tests5.core.fw._make import SPEC
from tests5.core.fw.test_core5_fw_host_forward import NET, PAIR, UFW, ours

OLD = "10.8.9.0/24"
UFW6 = ["-j ufw-before-logging-forward", "-j ufw-before-forward", "-j ufw-after-forward",
        "-j ufw-after-logging-forward", "-j ufw-reject-forward", "-j ufw-track-forward"]
UFW_CHAINS = {"ufw-before-logging-forward": [], "ufw-after-forward": [], "ufw-after-logging-forward": [],
              "ufw-track-forward": [], "ufw-user-forward": [],
              "ufw-before-forward": ["-m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT", "-j ufw-user-forward"]}
DOCKER = ["-j DOCKER-USER", "-j DOCKER-FORWARD"]
DOCKER_CHAINS = {"DOCKER-USER": ["-j RETURN"], "DOCKER-CT": [],
                 "DOCKER-FORWARD": ["-j DOCKER-CT", "-i docker0 ! -o docker0 -j ACCEPT"],
                 "DOCKER-ISOLATION-STAGE-2": ["-o docker0 -j DROP", "-j RETURN"]}


@pytest.fixture()
def nft(core_system):
    return _make.host(core_system)


@pytest.fixture()
def settle(core_as, core_tick, nft):
    def run(spec=SPEC):
        core_as("agent").call("fw.host_put", spec=spec)
        core_tick()
    return run


def _deletes_by_spec(ipt: Ipt) -> bool:
    return all(len(c) > 3 for c in ipt.inserts() if c[0] == "-D")


# ── что считается чужим запретом ─────────────────────────────────────────────
def test_ufw_deny_is_a_drop_policy(core_system, settle):
    ipt = Ipt(core_system, "DROP", UFW6, {**UFW_CHAINS, "ufw-reject-forward": []})
    settle()
    assert ipt.rules() == [*PAIR, *UFW6]


def test_ufw_reject_is_seen_in_the_chain_it_jumps_to(core_system, settle):
    """Отказ — безусловным REJECT в цепочке, куда FORWARD переходит безусловно; политика здесь
    ACCEPT, чтобы запрет был виден только по вложенной цепочке."""
    ipt = Ipt(core_system, "ACCEPT", UFW6,
              {**UFW_CHAINS, "ufw-reject-forward": ["-j REJECT --reject-with icmp-port-unreachable"]})
    settle()
    assert ipt.rules() == [*PAIR, *UFW6]


def test_docker_jumps_stay_below_our_block(core_system, settle):
    ipt = Ipt(core_system, "DROP", DOCKER, DOCKER_CHAINS)
    settle()
    assert ipt.rules() == [*PAIR, *DOCKER]


def test_docker_without_its_drop_policy_is_no_deny(core_system, settle):
    """После перезагрузки пересылку включает наш sysctl, и docker политику не меняет; условный
    DROP в его цепочке — не запрет всего."""
    ipt = Ipt(core_system, "ACCEPT", DOCKER, DOCKER_CHAINS)
    settle()
    assert ipt.rules() == DOCKER and ipt.inserts() == []


def test_a_final_reject_under_an_accept_policy_is_a_deny(core_system, settle):
    tail = ["-m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT", "-p icmp -j ACCEPT",
            "-m comment --comment final -j REJECT --reject-with icmp-host-prohibited"]
    ipt = Ipt(core_system, "ACCEPT", tail)
    settle()
    assert ipt.rules() == [*PAIR, *tail]


def test_a_conditional_drop_or_a_jump_to_an_accepting_chain_is_no_deny():
    text = ("-P FORWARD ACCEPT\n-N x\n-A FORWARD -i eth1 -j DROP\n-A FORWARD -j x\n"
            "-A x -o eth1 -j REJECT\n-A x -j RETURN\n")
    assert parse(text).deny is False
    assert parse(text + "-A FORWARD -g y\n-N y\n-A y -j DROP\n").deny is True


def test_the_quoted_mark_is_ours_and_an_unparsable_line_still_counts():
    got = parse('-P FORWARD DROP\n-A FORWARD -m comment --comment "a b\n'
                f'-A FORWARD -s {NET} -m comment --comment "awg-bot" -j ACCEPT\n')
    assert got.rules == (None, ("-s", NET))


# ── порядок ──────────────────────────────────────────────────────────────────
def test_our_lines_below_the_foreign_ones_move_to_the_top_by_spec(core_system, settle):
    ipt = Ipt(core_system, "DROP", [*UFW, *PAIR])
    settle()
    assert ipt.rules() == [*PAIR, *UFW]
    assert _deletes_by_spec(ipt) and [c[0] for c in ipt.inserts()] == ["-D", "-I", "-D", "-I"]


def test_a_copy_below_and_one_in_the_block_end_as_one_on_top(core_system, settle):
    """`-D` спецификацией снимает первое совпадение — копию в блоке: снимаются все, ставится одна."""
    ipt = Ipt(core_system, "DROP", [ours("-s"), *UFW, ours("-s")])
    settle()
    assert ipt.rules() == [*PAIR, *UFW]
    assert _deletes_by_spec(ipt)


def test_a_block_already_on_top_is_not_touched(core_system, core_tick, settle):
    ipt = Ipt(core_system, "DROP", [ours("-d"), ours("-s"), *UFW])
    settle()
    core_tick()
    assert ipt.inserts() == []


def test_without_a_deny_nothing_is_put_and_standing_lines_stay(core_system, settle):
    ipt = Ipt(core_system, "ACCEPT", [*UFW, ours("-s")])
    settle()
    assert ipt.rules() == [*UFW, ours("-s")] and ipt.inserts() == []


def test_a_deny_that_went_away_leaves_our_block_standing(core_system, core_tick, settle):
    """Посреди `ufw reload` политика на мгновение ACCEPT: блок остаётся."""
    ipt = Ipt(core_system, "DROP", UFW)
    settle()
    ipt.set(policy="ACCEPT")
    core_tick()
    assert ipt.rules() == [*PAIR, *UFW]


# ── подсети вне таблицы защиты ───────────────────────────────────────────────
def test_lines_of_a_subnet_gone_from_the_table_are_removed_and_the_foreign_stay(core_system, settle):
    foreign = f"-s {OLD} -j ACCEPT"
    ipt = Ipt(core_system, "DROP", [ours("-s", OLD), ours("-d", OLD), foreign, *UFW])
    settle()
    assert ipt.rules() == [*PAIR, foreign, *UFW]
    assert _deletes_by_spec(ipt)


def test_lines_of_a_gone_subnet_are_removed_without_a_deny_too(core_system, settle):
    ipt = Ipt(core_system, "ACCEPT", [*UFW, ours("-s", OLD), ours("-s")])
    settle()
    assert ipt.rules() == [*UFW, ours("-s")]


def test_narrowing_the_subnets_removes_the_dropped_pair(core_system, core_tick, settle):
    ipt = Ipt(core_system, "DROP", UFW)
    settle(replace(SPEC, tunnel_nets4=(NET, OLD)))
    settle()
    assert ipt.rules() == [*PAIR, *UFW]


def test_an_unread_chain_removes_nothing(core_system, settle):
    ipt = Ipt(core_system, "DROP", [ours("-s", OLD), *UFW])
    ipt.fail(ops=("-S",))
    settle()
    assert ipt.rules() == [ours("-s", OLD), *UFW] and ipt.inserts() == []
