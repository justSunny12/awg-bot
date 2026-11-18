"""Сборка службы хоста для гостевой зоны (`core/guest.py`): те же договоры `iface`, `fw`,
`route`, `host` в процессе гостевого экземпляра над исполнителем программ зоны — ровно
операции `GUEST_OPS`.

Цена ошибки: операция сверх перечня в сборке гостя — гостевой экземпляр (чужие данные и
токен) зовёт то, чего в зоне нет или что зоне не положено (юниты, модуль ядра, sshd хоста,
таблица хоста); операция перечня, отказавшая «классом», — у гостя молча не работают пиры,
блокировки или транзит.
"""
from __future__ import annotations

import dataclasses
import os

import pytest

from awgbot.core import guest
from awgbot.proto.errors import ApiError

from tests5.kit.core import assembly, contract, outcome

MODULES = ("iface", "fw", "route", "host")
ALL = [(m, name) for m in MODULES for name in sorted(contract.ops(m))]
INSIDE = [(m, n) for m, n in ALL if n in guest.GUEST_OPS[m]]
OUTSIDE = [(m, n) for m, n in ALL if n not in guest.GUEST_OPS[m]]


# ── состав сборки (договор) ──────────────────────────────────────────────────
def test_the_guest_build_carries_exactly_the_four_modules():
    assert set(guest.GUEST_OPS) == set(MODULES)
    assert [f.name for f in dataclasses.fields(guest.GuestHost)] == list(MODULES)


def test_every_guest_operation_is_an_operation_of_its_module():
    for module, names in guest.GUEST_OPS.items():
        assert names <= set(contract.ops(module)), sorted(names - set(contract.ops(module)))


def test_the_guest_runs_forty_two_operations_by_module():
    """15 операций интерфейсов над клонами, 5 — блокировки и учёт, 20 — транзит, 2 — факты хоста."""
    assert {m: len(guest.GUEST_OPS[m]) for m in MODULES} == {"iface": 15, "fw": 5, "route": 20, "host": 2}


@pytest.mark.parametrize("module, names", [
    ("iface", {"names", "handshake", "addrs_all", "peer_endpoint_live", "restart", "define", "define_result",
               "retire", "image"}),
    ("route", {"default_route", "default_devs", "link_routes", "link_routes6", "gw_policy", "gw_policy_put",
               "provision", "provision_result"}),
])
def test_what_the_zone_has_no_place_for_stays_outside(module, names):
    """Юнитов, интерфейса сервера с нуля, образа для пакета и обвязки маршрутизации хоста у
    гостя нет."""
    assert names <= set(contract.ops(module)) and not names & guest.GUEST_OPS[module]


def test_the_host_facts_of_the_guest_are_only_boot_and_metrics():
    assert guest.GUEST_OPS["host"] == {"boot", "metrics"}
    assert not {n for n in guest.GUEST_OPS["fw"] if n.startswith(("host_", "gw_"))}


# ── исполнение (тело) ────────────────────────────────────────────────────────
def _call(gh, module, name, opened):
    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    args = contract.sample_args(f"{module}.{name}", fd=fd)
    return getattr(getattr(gh, module), name)(**args)


@pytest.mark.parametrize("module, name", OUTSIDE, ids=[f"{m}.{n}" for m, n in OUTSIDE])
def test_an_operation_outside_the_list_is_denied_by_class_and_runs_nothing(core_system, core_guest, module, name):
    opened: list[int] = []
    try:
        with pytest.raises(ApiError) as e:
            _call(core_guest, module, name, opened)
    finally:
        for fd in opened:
            os.close(fd)
    outcome.assert_refusal(e.value, "denied", "class")
    assert core_system.calls() == [], f"{module}.{name} вне перечня запустил программы зоны"


@pytest.mark.parametrize("module, name", INSIDE, ids=[f"{m}.{n}" for m, n in INSIDE])
def test_an_operation_of_the_list_is_executed_not_denied_by_class(core_guest, module, name):
    """Операция перечня исполняется: ответ по договору или предметный отказ — но не класс."""
    opened: list[int] = []
    try:
        got = _call(core_guest, module, name, opened)
    except ApiError as e:
        assert (e.name, e.data.get("why")) != ("denied", "class"), f"{module}.{name} отказан классом: {e!r}"
        outcome.check_refusal(e)
    else:
        outcome.check_answer(f"{module}.{name}", got)
    finally:
        for fd in opened:
            os.close(fd)


def test_the_guest_programs_go_only_through_the_zone_runner(core_system, core_guest):
    """Гость программ сам не запускает: всё, что исполнено, — через исполнитель зоны (его
    журнал), и ни одной программы на диске корня."""
    opened: list[int] = []
    try:
        for module, name in INSIDE:
            try:
                _call(core_guest, module, name, opened)
            except ApiError:
                pass
    finally:
        for fd in opened:
            os.close(fd)
    assert all(c.cwd == "zone" for c in core_system.calls()), [c for c in core_system.calls() if c.cwd != "zone"]


def test_a_program_of_the_zone_that_outlives_its_term_is_a_refusal_not_a_hang(core_system, core_guest):
    """`TimeoutError` исполнителя зоны — отказ операции, а не исключение мимо договора."""
    core_system.program("awg", hang=True, install=False)
    core_system.program("ip", hang=True, install=False)
    with pytest.raises(ApiError) as e:
        core_guest.iface.show(iface="awg0")
    outcome.check_refusal(e.value)


@pytest.mark.parametrize("state", [None, "dir"])
def test_the_build_takes_memory_or_a_directory_for_accepted_images(core_system, core_zone, state):
    folder = core_system.dir("/var/lib/awg-bot-guest/state", 0o700) if state else None
    gh = assembly.guest_host(core_system, core_zone, state=folder)
    assert isinstance(gh, guest.GuestHost)
    got = gh.fw.drop_get()
    outcome.check_answer("fw.drop_get", got)
