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
# исполнение проверяется у модулей с телом в этой ветке; у прочих — только отказ вне перечня
RUN = [(m, n) for m, n in INSIDE if assembly.present(m)]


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


@pytest.mark.parametrize("module, name", RUN, ids=[f"{m}.{n}" for m, n in RUN])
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
        for module, name in RUN:
            try:
                _call(core_guest, module, name, opened)
            except ApiError:
                pass
    finally:
        for fd in opened:
            os.close(fd)
    assert all(c.cwd == "zone" for c in core_system.calls()), [c for c in core_system.calls() if c.cwd != "zone"]


@pytest.mark.parametrize("state", [None, "dir"])
def test_the_build_takes_memory_or_a_directory_and_answers_both_ways(core_system, core_zone, state):
    folder = core_system.dir("/var/lib/awg-bot-guest/state", 0o700) if state else None
    gh = assembly.guest_host(core_system, core_zone, state=folder)
    assert isinstance(gh, guest.GuestHost)
    outcome.assert_refusal(_refused(gh.host.smart, dev="/dev/sda"), "denied", "class")


def test_accepted_images_live_in_the_named_directory_closed_to_others(core_system, core_zone):
    """Каталог образов — сам `state`: свой, закрытый для группы и остальных."""
    folder = core_system.dir("/var/lib/awg-bot-guest/state", 0o755)
    assembly.guest_host(core_system, core_zone, state=folder)
    assert core_system.mode(core_system.logical(folder)) == 0o700


def test_without_a_directory_the_build_writes_nothing(core_system, core_zone):
    """Образы в памяти процесса: сборка ничего не кладёт на диск."""
    core_system.dir("/var/lib/awg-bot-guest/awg", 0o700)
    core_system.file("/var/lib/awg-bot-guest/dnsmasq/lists.conf", b"", 0o644)
    before = core_system.tree("/")
    dirs = sorted(p for p, _d, _f in os.walk(core_system.root))
    assembly.guest_host(core_system, core_zone, state=None)
    assert core_system.tree("/") == before
    assert sorted(p for p, _d, _f in os.walk(core_system.root)) == dirs


def _refused(fn, **kwargs):
    with pytest.raises(ApiError) as e:
        fn(**kwargs)
    return e.value


@pytest.mark.parametrize("scale", [0, -0.5, 1.5])
def test_a_time_scale_outside_zero_to_one_does_not_build(core_system, core_zone, scale):
    """Множитель сроков гостя — тот же, что у службы хоста сервера: больше нуля и не больше одного."""
    with pytest.raises(ValueError):
        assembly.guest_host(core_system, core_zone, scale=scale)


# ── аргументы не по форме ────────────────────────────────────────────────────
@pytest.mark.parametrize("module, name, kwargs, path", [
    ("iface", "params", {"iface": "../awg0"}, "$.iface"),
    ("iface", "peer_put", {"iface": "awg0", "peer": "not-a-peer"}, "$.peer"),
    ("route", "ping", {"addr": "198.51.100.300", "count": 1, "timeout": 1}, "$.addr"),
    ("route", "ping", {"addr": "198.51.100.1", "count": 99, "timeout": 1}, "$.count"),
    ("fw", "drop_put", {"addrs": ("198.51.100.1/24",), "gen": 1}, "$.addrs[0]"),
], ids=["iface-name", "iface-peer-type", "route-addr", "route-count-limit", "fw-addr"])
def test_an_argument_out_of_shape_is_invalid_like_the_wire_and_reaches_no_body(core_system, core_guest, module,
                                                                               name, kwargs, path):
    """Провода у гостя нет: аргумент не по типам договора отвечает тем же `invalid`, что ответил
    бы провод, — до тела и до программ зоны."""
    with pytest.raises(ApiError) as e:
        getattr(getattr(core_guest, module), name)(**kwargs)
    assert e.value.name == "invalid" and e.value.data.get("path") == path, e.value
    assert e.value.data.get("why") in ("shape", "type", "above_max"), e.value
    assert core_system.calls() == [], f"{module}.{name} с аргументом не по форме запустил программы зоны"


def test_a_positional_argument_is_checked_the_same(core_guest):
    with pytest.raises(ApiError) as e:
        core_guest.iface.params("../awg0")
    outcome.assert_refusal(e.value, "invalid", "shape")
