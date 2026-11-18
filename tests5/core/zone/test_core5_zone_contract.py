"""`zone` по договору без исполнения: состав, вид и класс времени, секреты, классы клиентов,
права процесса открытия на значение аргумента, гостевая сборка без зоны и размеры зоны —
чистые функции договора.

Цена ошибки: операция зоны, открытая процессу открытия сверх его четырёх, — песочница
резерва снимает зону, ставит пакеты или пишет гостю снимок реплики; терминалу — действие над
хостом мимо агента; гостевой экземпляр, получивший операции зоны, — чужие данные правят свою
же оболочку; размер хранилища ниже трёх копий базы — гость не встаёт на базе основы, а
потолок памяти ниже веса гостя — его убивает OOM посреди переезда.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core import guest
from awgbot.core.zone import model as zm

from tests5.kit.core import contract, outcome

OPS = sorted(contract.ops("zone"))
S, A, R = "script", "apply", "read"
TABLE = {
    "plan": ("read", A, False), "state": ("read", R, False), "live": ("read", A, False),
    "iface_show": ("read", R, False), "guest_sizes": ("read", R, False), "guest_get": ("read", R, True),
    "link_put": ("act", A, False), "link_del": ("act", A, False),
    "shell": ("act", S, False), "store_mount": ("act", A, False), "take": ("act", S, False),
    "serve": ("act", S, False), "relay": ("act", S, False), "relay_flush": ("act", A, False),
    "teardown": ("act", S, False), "wipe": ("act", S, False), "guest_mem": ("act", A, False),
    "install_tools": ("act", A, False),
    "guest_start": ("act", S, False), "guest_stop": ("act", S, False), "guest_active": ("read", R, False),
    "guest_put": ("act", A, False),
    "open_start": ("act", A, False), "open_send": ("act", A, False), "open_state": ("read", R, False),
    "open_stop": ("act", A, False), "webhook_cert": ("act", S, False),
    "quo_state": ("read", A, False), "quo_up": ("act", S, False), "quo_down": ("act", S, False),
    "quo_wipe": ("act", S, False),
}
OPEN = {"store_mount", "take", "webhook_cert", "guest_put"}
CLI = {"plan", "state", "live", "teardown", "wipe", "open_start", "open_state", "open_stop"}


def test_the_module_has_exactly_the_thirty_one_operations_of_the_table():
    """`status` и `quo_status` сняты (типизированные чтения `live`, `quo_state`)."""
    assert set(OPS) == set(TABLE), sorted(set(OPS) ^ set(TABLE))
    assert len(OPS) == 31 and not {"status", "quo_status"} & set(OPS)


@pytest.mark.parametrize("name", OPS)
def test_kind_time_class_and_secret_are_those_of_the_table(name):
    op = f"zone.{name}"
    assert (contract.kind(op), contract.time_class(op), contract.secret(op)) == TABLE[name], op


@pytest.mark.parametrize("name", OPS)
def test_classes_are_the_agent_the_opening_four_and_the_terminal_eight(name):
    want = {"agent"} | ({"open"} if name in OPEN else set()) | ({"cli"} if name in CLI else set())
    assert contract.clients(f"zone.{name}") == want, name


def test_the_only_actions_open_to_the_terminal_are_the_emergency_ones():
    """Снятие зоны при неподнявшемся агенте и прямая форма открытия резерва."""
    acts = {n for n in CLI if contract.kind(f"zone.{n}") == "act"}
    assert acts == {"teardown", "wipe", "open_start", "open_stop"}, acts


@pytest.mark.parametrize("op, cls", [(f"zone.{n}", c) for n in OPS for c in contract.closed_to(f"zone.{n}")])
def test_a_closed_class_is_denied_and_nothing_runs_or_lands(core_system, core_as, op, cls):
    opened: list[int] = []

    def fd():
        opened.append(contract.scratch_fd())
        return opened[-1]
    try:
        caller = core_as(cls)
        caller.hello()
        before = core_system.tree("/")
        err = caller.refused(op, **contract.sample_args(op, fd=fd))
    finally:
        for f in opened:
            os.close(f)
    outcome.assert_refusal(err, "denied", "class")
    assert core_system.calls() == [], f"{op} от {cls} запустил программу"
    assert core_system.tree("/") == before, f"{op} от {cls} тронул файлы хоста"


@pytest.mark.parametrize("name", ["rep.bin", "tg_pool.json"])
def test_the_opening_process_may_put_only_the_webhook_mark(core_system, core_as, name):
    """Права класса на значение аргумента: процессу открытия — только `tg_take`."""
    fd = contract.scratch_fd()
    try:
        err = core_as("open").refused("zone.guest_put", name=name, data=fd)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "denied", "class")
    assert core_system.calls() == []


def _not_class_refusal(caller, op, **kw):
    try:
        got = caller.call(op, **kw)
    except Exception as e:                          # noqa: BLE001 — модуль без тела отвечает сбоем
        assert (getattr(e, "name", None), getattr(e, "data", {}).get("why")) != ("denied", "class"), e
    else:
        outcome.check_answer(op, got)


def test_the_opening_process_reaches_the_executor_with_the_webhook_mark(core_as):
    fd = contract.scratch_fd()
    try:
        _not_class_refusal(core_as("open"), "zone.guest_put", name="tg_take", data=fd)
    finally:
        os.close(fd)


@pytest.mark.parametrize("op, cls", [(f"zone.{n}", "open") for n in sorted(OPEN - {"guest_put"})]
                         + [(f"zone.{n}", "cli") for n in ("plan", "state", "open_state")])
def test_an_opened_class_reaches_the_executor(core_as, op, cls):
    _not_class_refusal(core_as(cls), op, **contract.sample_args(op))


# ── гость ────────────────────────────────────────────────────────────────────
def test_the_guest_build_has_no_zone_and_no_update():
    """Гостевой экземпляр к службе хоста не ходит; в его сборке операций зоны и установки нет:
    свою оболочку, хранилище и выпуск хоста гость не трогает."""
    assert "zone" not in guest.GUEST_OPS and "update" not in guest.GUEST_OPS
    assert not hasattr(guest.GuestHost, "zone") and not hasattr(guest.GuestHost, "update")


def test_the_guest_host_service_offers_nothing_of_the_zone(core_guest):
    for name in ("zone", "update"):
        assert getattr(core_guest, name, None) is None, f"у сборки гостя есть модуль {name}"


# ── размеры зоны ─────────────────────────────────────────────────────────────
MIB = 1 << 20


def test_the_size_constants_are_those_of_the_contract():
    assert (zm.OPEN_MEM_FLOOR_MB, zm.GUEST_PROC_MB, zm.GUEST_MEM_FLOOR_MB, zm.STORE_FLOOR_MB, zm.STORE_CEIL_MB,
            zm.GUEST_HOST_KEEP_MB) == (192, 288, 400, 32, 4096, 256)
    assert zm.DB_SIZE_CEIL == 4096 * MIB and zm.STORE_MB_MAX == zm.STORE_CEIL_MB
    assert (zm.TAKE_S, zm.TOOLS_S) == (240, 1200), "сроки заданий зоны и пакетов"


@pytest.mark.parametrize("db_mb", [0, 1, 5, 50, 300, 1365, 2000, 10_000])
def test_the_store_holds_three_copies_of_the_base_within_floor_and_ceiling(db_mb):
    got = zm.store_mb(db_mb * MIB)
    assert zm.STORE_FLOOR_MB <= got <= zm.STORE_CEIL_MB, got
    assert got >= min(3 * db_mb, zm.STORE_CEIL_MB), f"хранилище {got} МБ не держит трёх копий базы {db_mb} МБ"


def test_an_empty_base_gets_the_floor_and_a_huge_one_the_ceiling():
    assert zm.store_mb(0) == zm.STORE_FLOOR_MB
    assert zm.store_mb(zm.DB_SIZE_CEIL * 4) == zm.STORE_CEIL_MB


@pytest.mark.parametrize("db_mb", [0, 10, 200, 1000])
def test_the_guest_weight_is_its_process_the_base_in_memory_and_the_store(db_mb):
    need = zm.guest_need_mb(db_mb * MIB)
    assert need >= zm.GUEST_PROC_MB + db_mb + zm.store_mb(db_mb * MIB), need


@pytest.mark.parametrize("db_mb", [0, 10, 200, 1000])
def test_the_guest_ceiling_is_its_weight_with_a_margin_never_below_the_floor(db_mb):
    got = zm.guest_memory_mb(db_mb * MIB)
    assert got >= max(zm.guest_need_mb(db_mb * MIB), zm.GUEST_MEM_FLOOR_MB), got


def test_the_opening_ceiling_never_goes_below_its_floor_and_grows_with_each_size():
    assert zm.open_memory_mb(0) >= zm.OPEN_MEM_FLOOR_MB
    base = zm.open_memory_mb(100 * MIB, 100 * MIB, 100 * MIB)
    assert zm.open_memory_mb(1000 * MIB, 100 * MIB, 100 * MIB) > base
    assert zm.open_memory_mb(100 * MIB, 1000 * MIB, 100 * MIB) > base
    assert zm.open_memory_mb(100 * MIB, 100 * MIB, 1000 * MIB) > base


def test_the_sizes_never_shrink_as_the_base_grows():
    sizes = [i * 37 * MIB for i in range(60)]
    for fn in (zm.store_mb, zm.guest_need_mb, zm.guest_memory_mb, zm.open_memory_mb):
        got = [fn(s) for s in sizes]
        assert got == sorted(got), f"{fn.__name__} убывает с ростом базы: {got}"
