"""Правило «что считается проблемой» — у монитора (`Health.problems`), а не у бота.

Цена ошибки: «не проверено» тихих групп (свои списки ждут синхронизации, SMB не опрошен, порт sshd не узнан) рисует
на панели красное и число проблем, которых нет; проверка, которая перевыставится сама через минуту, будит человека;
первый замер счётчиков локальной сети — «авария» на каждом старте агента; обвязка, которую проверить нечем, без
числа проблем — панель зелёная, когда смотреть надо.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.mon.model import Note

from ._make import chk, mon_stand, tick


def _problems(tmp_path, **groups) -> int:
    st, scene = mon_stand(tmp_path)
    scene.checks = (chk("guard", True),)
    scene.ssh_checks = scene.lan_checks = scene.svc_checks = scene.own_checks = scene.rsv_checks = ()
    for name, checks in groups.items():
        setattr(scene, name, checks)
    tick(st, scene)
    return st.api.state().problems                            # type: ignore[no-any-return]


def test_a_healthy_gateway_has_no_problems(tmp_path):
    assert _problems(tmp_path) == 0


def test_a_failed_check_is_a_problem(tmp_path):
    assert _problems(tmp_path, checks=(chk("guard", True), chk("chains", False), chk("unit", False))) == 2


def test_a_failed_check_that_heals_itself_is_not_a_problem(tmp_path):
    assert _problems(tmp_path, checks=(chk("tg_route", False, heal=True), chk("client_masq", False, heal=True))) == 0


@pytest.mark.parametrize("group, code", [("svc", "smb_own"), ("own", "own_lists"), ("ssh", "ssh_port")])
def test_not_checked_in_a_quiet_group_is_not_a_problem(tmp_path, group, code):
    field = {"svc": "svc_checks", "own": "own_checks", "ssh": "ssh_checks"}[group]
    assert _problems(tmp_path, **{field: (chk(code, None, group),)}) == 0


def test_not_checked_waiting_for_the_first_tick_is_not_a_problem(tmp_path):
    assert _problems(tmp_path, lan_checks=(chk("lan_traffic", None, "lan", note=Note("first_tick")),
                                           chk("lan_dns", None, "lan", note=Note("first_tick")))) == 0


def test_not_checked_with_the_heal_mark_is_not_a_problem(tmp_path):
    assert _problems(tmp_path, checks=(chk("router_masq", None, heal=True),),
                     ssh_checks=(chk("ssh_filter", None, "ssh", heal=True),)) == 0


@pytest.mark.parametrize("field, check", [("checks", chk("chains", None, note=Note("unread"))),
                                          ("lan_checks", chk("resolver", None, "lan")),
                                          ("rsv_checks", chk("rsv_link", None, "rsv"))])
def test_not_checked_outside_the_quiet_groups_is_a_problem(tmp_path, field, check):
    """Обвязку, транзит или резерв проверить нечем — человеку есть что делать: это проблема на панели (тревоги нет —
    её дают только непрошедшие)."""
    assert _problems(tmp_path, **{field: (check,)}) == 1


def test_a_switched_off_function_is_not_a_problem_even_failed(tmp_path):
    """Выключенная функция строкой на экран не идёт и в счёт не входит, каким бы ни было её `ok`."""
    assert _problems(tmp_path, checks=(chk("ip_forward", False, off=True), chk("peer_nets", None, off=True))) == 0


def test_soft_groups_still_count_their_failed_checks(tmp_path):
    """Мягкая группа — не авария обвязки, но её поломка на панели — проблема."""
    assert _problems(tmp_path, lan_checks=(chk("transit", False, "lan"),), svc_checks=(chk("smb_peers", False, "svc"),),
                     own_checks=(chk("own_lists", False, "own"),), rsv_checks=(chk("rsv_link", False, "rsv"),)) == 4


def test_the_checks_are_shown_with_their_groups_and_notes_as_the_modules_gave_them(tmp_path):
    st, scene = mon_stand(tmp_path)
    given = chk("ssh_port", False, "ssh", heal=True, note=Note("not_on_port", number=2222))
    scene.ssh_checks = (given,)
    tick(st, scene)
    got = [c for c in st.api.state().checks if c.code == "ssh_port"]
    assert got == [given], "проверка соседа дошла до экрана не такой, какой он её отдал"
