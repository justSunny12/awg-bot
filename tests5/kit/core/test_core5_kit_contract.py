"""Обвязка глазами договора: образцы аргументов, классы по реестру, сверка исхода и отказа.

Цена ошибки: образец, не проходящий кодек, превращает тест «чужому классу — отказ» в отказ
разбора аргументов; сверка исхода, пропускающая `Ran(ok)` без `how`, пропускает и нарушенный
инвариант у тела; отказ с причиной вне перечня договора, принятый как верный, расходится с
тем, что модуль агента вправе разбирать.
"""
from __future__ import annotations

import os
from typing import Literal

import pytest

from awgbot.core.host.model import KERNELS, Kernels, PortHolder
from awgbot.core.model import Ran
from awgbot.proto import codec
from awgbot.proto.errors import WIRE_WHY, ApiError

from tests5.kit.core import contract, outcome

ALL_OPS = contract.all_ops()


def test_every_module_of_the_contract_is_known_to_the_kit():
    """Модули с договором — ровно каталоги `awgbot/core/*/api.py` (у `os` договора нет)."""
    found = sorted(p.name for p in (contract.REPO / "awgbot/core").iterdir() if (p / "api.py").is_file())
    assert found == sorted(contract.MODULES), found


@pytest.mark.parametrize("op", ALL_OPS)
def test_sample_arguments_of_every_operation_pass_its_wire_codec(op):
    """Образец аргументов годится проводу для каждой операции договора: отказ теста класса —
    отказ класса, а не разбора."""
    fds: list[int] = []

    def fd() -> int:
        fds.append(contract.scratch_fd())
        return fds[-1]
    try:
        args = contract.sample_args(op, fd=fd)
        mc = codec.MethodCodec(contract.op_fn(op), owner=op.split(".")[0])
        plain = {k: (0 if k in mc.fd_params else v) for k, v in args.items()}
        mc.encode_params(plain)
    finally:
        for f in fds:
            os.close(f)


def test_given_arguments_override_the_sample_and_unknown_ones_are_a_test_error():
    assert contract.sample_args("host.port_busy", port=2222) == {"port": 2222}
    with pytest.raises(TypeError):
        contract.sample_args("host.port_busy", nope=1)


def test_an_operation_without_a_registry_record_is_the_agents_only():
    assert contract.clients("host.boot") == frozenset({"agent"})
    assert contract.closed_to("host.boot") == ["cli"]


def test_registry_records_give_the_named_classes():
    assert contract.clients("unit.state") == frozenset({"agent", "cli"})
    assert contract.closed_to("job.running") == []


def test_kind_time_and_secret_come_from_the_contract_marks():
    assert (contract.kind("files.export"), contract.time_class("files.export"), contract.secret("files.export")) \
        == ("read", "apply", True)
    assert (contract.kind("unit.restart"), contract.time_class("unit.restart")) == ("act", "script")
    assert contract.returns_fd("net.socket") and contract.fd_params("unit.adapter_put") == ("secret",)


def test_scratch_fd_is_a_regular_file_read_from_its_start():
    fd = contract.scratch_fd(b"DUMMY-token\n")
    try:
        assert os.read(fd, 100) == b"DUMMY-token\n"
    finally:
        os.close(fd)


# ── исход исполнения ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("ran", [Ran("ok", "done"), Ran("refused", why="sshd_check"), Ran("timeout"),
                                 Ran("ok", "done", warns=("dkms_remove",), text="x" * 1000)])
def test_well_formed_outcomes_pass(ran):
    outcome.check_ran(ran)


@pytest.mark.parametrize("ran", [Ran("ok"), Ran("ok", "done", why="usage"), Ran("refused"),
                                 Ran("refused", "done", why="usage"), Ran("timeout", "done"),
                                 Ran("timeout", why="usage"), Ran("refused", why="usage", warns=("dkms_remove",)),
                                 Ran("refused", why="no_such_code"), Ran("ok", "done", warns=("no_such",)),
                                 Ran("ok", "done", text="x" * 1001)])
def test_broken_outcomes_fail_the_check(ran):
    with pytest.raises(AssertionError):
        outcome.check_ran(ran)


def test_assert_ran_checks_end_how_why_and_warns_exactly():
    outcome.assert_ran(Ran("ok", "pruned", warns=("dkms_remove",)), "ok", how="pruned", warns=("dkms_remove",))
    for bad in [dict(end="refused"), dict(end="ok", how="nothing"), dict(end="ok", warns=())]:
        with pytest.raises(AssertionError):
            outcome.assert_ran(Ran("ok", "pruned", warns=("dkms_remove",)), **bad)
    with pytest.raises(AssertionError, match="вне перечня"):
        outcome.assert_ran(Ran("refused", why="usage"), "refused", why="not_a_code")


def test_a_value_is_checked_by_the_wire_codec_and_by_invariants():
    outcome.check_value(Ran[Literal["done"]], Ran("ok", "done"))
    with pytest.raises(AssertionError):
        outcome.check_value(Ran[Literal["done"]], Ran("ok", "same"))          # вариант вне перечня операции
    with pytest.raises(AssertionError):
        outcome.check_value(Ran[Literal["done"]], Ran("ok"))                  # инвариант
    with pytest.raises(AssertionError):
        outcome.check_value(Kernels, Kernels(KERNELS + 1, KERNELS + 1, tuple(f"k{i}" for i in range(KERNELS + 1))))
    outcome.check_value(PortHolder | None, None)


def test_a_nested_outcome_is_checked_too():
    from awgbot.core.job.model import Job
    assert outcome.problems(Job("a" * 16, "sshdport", Ran("ok"))) == ["$.ran: ran_ok"]


# ── отказы ───────────────────────────────────────────────────────────────────
def test_a_refusal_is_checked_against_the_list_of_its_name():
    outcome.check_refusal(ApiError("failed", {"why": "exit", "program": "ss", "code": 1, "detail": "boom"}))
    outcome.check_refusal(ApiError("denied", {"why": "copy"}))
    outcome.check_refusal(ApiError("invalid", {"why": "not_listed", "path": "$.name"}))
    outcome.check_refusal(ApiError("stale", {"gen": 3}))
    outcome.check_refusal(ApiError("timeout", {"why": "unit", "program": "systemctl", "seconds": 67}))
    for bad in [ApiError("timeout", {"seconds": 4}), ApiError("timeout", {"why": "budget", "seconds": 4}),
                ApiError("failed", {"why": "nope"}), ApiError("denied", {"why": "install_busy"}), ApiError("denied", {"why": "installing"}),
                ApiError("limit", {"why": "confs"}), ApiError("stale", {"why": "x", "gen": 1}),
                ApiError("failed", {"why": "read", "detail": "x" * 1001})]:
        with pytest.raises(AssertionError):
            outcome.check_refusal(bad)


def test_assert_refusal_compares_name_why_and_named_data():
    err = ApiError("unavailable", {"why": "program", "program": "ss"})
    outcome.assert_refusal(err, "unavailable", "program", program="ss")
    with pytest.raises(AssertionError):
        outcome.assert_refusal(err, "unavailable", "program", program="systemctl")
    with pytest.raises(AssertionError):
        outcome.assert_refusal(err, "failed", "program")
    with pytest.raises(AssertionError, match="вне перечня"):
        outcome.assert_refusal(err, "unavailable", "not_a_code")


def test_the_cut_of_a_unit_is_the_only_cause_of_timeout():
    """`timeout` службы хоста значит одно — срез `systemctl` над юнитом; срок чтения — `failed{why: timeout}`."""
    # сверх слов провода (срез чтения строки транспортом) — только срез юнита
    assert outcome.REASONS["timeout"] - WIRE_WHY["timeout"] == frozenset({"unit"})


@pytest.mark.parametrize("op, name, why, gap", [
    ("route.src_put", "limit", "sets", False),           # названо докстрокой операции
    ("route.set_del", "limit", "sets", True),            # код перечня, договор операции его не называет
    ("iface.show", "invalid", "unknown", False),         # названо шапкой модуля
    ("route.set_del", "failed", "exit", False),          # общий код шапки core/model.py
    ("route.set_del", "denied", "class", False),         # слово провода: называет провод
    ("route.set_del", "invalid", "zz", False),           # вне перечней — дело check_refusal
])
def test_a_refusal_the_contract_of_its_operation_does_not_name_is_a_gap(op, name, why, gap):
    found = outcome.unnamed(op, ApiError(name, {"why": why}))
    assert (found is not None) is gap, found


def test_the_common_codes_are_read_from_the_model_header():
    assert {("failed", "exit"), ("failed", "spawn"), ("unavailable", "program"), ("failed", "read")} <= outcome.COMMON
