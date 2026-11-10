"""Факты о хосте у агента (infra/hostfacts): фасад поверх core (`host.smart`,
`host.throttled`, `host.awg_module`, `host.awg_prune`) и его вызывающие —
экран «Сервер» и уборка прежних сборок на финале переезда.

Сами программы — у core (tests/unit/test_core_host_facts.py); здесь core — в
том же процессе над подставным хостом (`core_inproc`).

Цена ошибки:
- отказ core принят за факт — «модуля нет», «SMART спрашивать не о чем»;
- отказ core уронил экран «Сервер» или финал переезда, который к уборке
  сборок уже состоялся;
- гостевой экземпляр дошёл до core хоста.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.infra import hostfacts
from awgbot.proto.errors import ApiError
from tests.corekit import SCRIPTS

pytestmark = pytest.mark.unit

MODINFO = ("modinfo", "amneziawg")
PRUNE = (SCRIPTS + "awg-kernel-install.sh", "prune")
TIMEOUT = {"why": "timeout", "tail": ""}
READS = [lambda: hostfacts.smart("/dev/sda"), hostfacts.throttled, hostfacts.awg_module]
READ_PROGRAMS = [("smartctl", "-H"), ("vcgencmd", "get_throttled"), MODINFO]


# ── чтения ───────────────────────────────────────────────────────────────────

def test_the_reads_return_plain_values(core_inproc):
    core_inproc.facts.module = ("3.1.20260812", "ABCDEF")
    core_inproc.facts.smart, core_inproc.facts.throttled = 8, "throttled=0x50005\n"
    before = hostfacts.refusals()
    assert hostfacts.smart("/dev/sda") == "FAIL" and hostfacts.throttled() == 0x50005
    assert hostfacts.awg_module() == ("3.1.20260812", "ABCDEF")
    core_inproc.facts.module = core_inproc.facts.smart = core_inproc.facts.throttled = None
    assert hostfacts.smart("/dev/sda") is None and hostfacts.throttled() is None, "программ нет — смотреть нечем"
    assert hostfacts.awg_module() == ("", ""), "модуля нет — это ответ"
    assert hostfacts.refusals() == before, "ответы «нечем посмотреть» и «модуля нет» отказами не считаются"


@pytest.mark.parametrize("answer", [
    ApiError("failed", {"cmd": "x", **TIMEOUT}),
    ApiError("failed", {"cmd": "x", "why": "spawn", "os": "EACCES"}),
    ApiError("busy", {"why": "executor"}),
    Done(0, "не по форме\n", "")])
def test_a_refusal_of_the_host_service_is_unknown_and_is_counted(core_inproc, answer):
    """«Не узнать» — `None`, как прежде при отказе самой программы, но отличимо
    от ответа: счёт отказов растёт, и кэш вызывающего такой ответ не берёт."""
    for call, program in zip(READS, READ_PROGRAMS):
        if isinstance(answer, Done) and program[0] == "smartctl":
            continue                                     # вердикт SMART — по коду, вывод не читается
        core_inproc.host.on(program, answer)
        before = hostfacts.refusals()
        assert call() is None
        assert hostfacts.refusals() == before + 1, program


def test_a_device_out_of_the_contract_is_unknown_without_a_program(core_inproc):
    before = hostfacts.refusals()
    assert hostfacts.smart("/dev/" + "a" * 80) is None and hostfacts.smart("/dev/../etc/shadow") is None
    assert hostfacts.refusals() == before + 2 and core_inproc.host.events == []


def test_the_guest_instance_never_reaches_core(core_inproc, monkeypatch):
    """Гостевой экземпляр core хоста не зовёт: чтения — «не узнать» (и это не
    отказ службы хоста), уборка сборок — отказ словами."""
    monkeypatch.setattr(config, "GUEST", True)
    core_inproc.facts.module, core_inproc.facts.smart = ("3.1.20260812", "ABCDEF"), 0
    before = hostfacts.refusals()
    for call in READS:
        assert call() is None
    assert hostfacts.awg_prune() == (False, hostfacts.GUEST_REFUSED)
    assert hostfacts.refusals() == before
    assert core_inproc.calls == [] and core_inproc.host.events == []


# ── экран «Сервер» ───────────────────────────────────────────────────────────

@pytest.fixture()
def no_tag(monkeypatch):
    """Тега сборки нет (собирали не мы): на экране — строка версии модуля."""
    from awgbot.infra import awglock
    monkeypatch.setattr(awglock, "built_module_tag", lambda: "")
    monkeypatch.setattr(awglock, "module_tag", lambda: "")


def test_the_server_screen_takes_the_module_version_from_the_host_service(services, core_inproc, no_tag):
    core_inproc.facts.module = ("3.1.20260812", "ABCDEF")
    assert services.server_screen()["kernel"] == "3.1.20260812"
    assert core_inproc.host.commands().count(MODINFO) == 1
    core_inproc.facts.module = None
    assert services.server_screen()["kernel"] == "", "модуля нет — пустая строка, как прежде"


@pytest.mark.parametrize("answer", [
    ApiError("failed", {"cmd": "modinfo", **TIMEOUT}),
    ApiError("unavailable", {"cmd": "modinfo"}),
    Done(0, "не по форме\n", "")])
def test_the_server_screen_draws_with_the_module_unknown(services, core_inproc, no_tag, answer):
    core_inproc.host.on(MODINFO, answer)
    screen = services.server_screen()
    assert screen["kernel"] == "" and screen["iface"] == config.AWG_INTERFACE


def test_the_server_screen_of_the_guest_does_not_ask_core(services, core_inproc, no_tag, monkeypatch):
    """Гостевой экземпляр: версия модуля — «не узнать» (пустая строка), core хоста не спрошен."""
    core_inproc.facts.module = ("3.1.20260812", "ABCDEF")
    seen = len(core_inproc.calls)
    monkeypatch.setattr(config, "GUEST", True)
    assert services.server_screen()["kernel"] == ""
    assert "host.awg_module" not in core_inproc.calls[seen:] and MODINFO not in core_inproc.host.commands()


def test_the_built_tag_still_wins_over_the_module_version(services, core_inproc, monkeypatch):
    from awgbot.infra import awglock
    core_inproc.facts.module = ("3.1.20260812", "ABCDEF")
    monkeypatch.setattr(awglock, "built_module_tag", lambda: "v3.1.20260906")
    assert services.server_screen()["kernel"] == "v3.1.20260906"


# ── уборка прежних сборок ────────────────────────────────────────────────────

def test_prune_reports_the_last_line_of_the_script(core_inproc):
    core_inproc.host.on(PRUNE, Done(0, "[awg] прежних сборок убрано: 2; остаётся v3.1.20260906\n", "  $ depmod -a\n"))
    assert hostfacts.awg_prune() == (True, "[awg] прежних сборок убрано: 2; остаётся v3.1.20260906")
    run = [e for e in core_inproc.host.events if e.kind == "run"][-1]
    assert (run.argv, run.env) == (PRUNE, {"AWG_LOCK": SCRIPTS + "awg.lock"})


@pytest.mark.parametrize("answer, said", [
    (Done(1, "", "[awg:ОШИБКА] на диске не тег манифеста — сначала install\n"),
     "[awg:ОШИБКА] на диске не тег манифеста — сначала install"),
    (ApiError("failed", {"cmd": "awg-kernel-install.sh", **TIMEOUT}), "скрипт уборки сборок не отработал за 110 с"),
    (ApiError("unavailable", {"cmd": "awg-kernel-install.sh"}),
     "уборка прежних сборок модуля ядра: служба хоста отказала (unavailable) — awg-kernel-install.sh"),
    (ApiError("failed", {"cmd": "awg-kernel-install.sh", "why": "spawn", "os": "EACCES"}),
     "уборка прежних сборок модуля ядра: служба хоста отказала (failed, spawn, EACCES) — awg-kernel-install.sh")])
def test_prune_refusals_come_back_as_words_not_exceptions(core_inproc, answer, said):
    core_inproc.host.on(PRUNE, answer)
    assert hostfacts.awg_prune() == (False, said)


@pytest.mark.parametrize("answer, level, said", [
    (Done(0, "[awg] прежних сборок убрано: 1; остаётся v3.1.20260906\n", ""), logging.INFO,
     "prune: [awg] прежних сборок убрано: 1; остаётся v3.1.20260906"),
    (Done(1, "", "[awg:ОШИБКА] работает модуль прежних исходников — сначала reload (или перезагрузка), потом prune\n"),
     logging.WARNING, "prune: прежние сборки не убраны: [awg:ОШИБКА] работает модуль прежних исходников — "
                      "сначала reload (или перезагрузка), потом prune"),
    (ApiError("busy", {"why": "executor"}), logging.WARNING,
     "prune: прежние сборки не убраны: уборка прежних сборок модуля ядра: служба хоста занята (executor)")])
def test_the_final_of_the_migration_only_warns_when_prune_fails(core_inproc, caplog, answer, level, said):
    """Переезд к уборке уже состоялся: отказ — строка в журнал, исключения нет."""
    from awgbot.domain.migration.exits import MigrationExitsMixin
    core_inproc.host.on(PRUNE, answer)
    with caplog.at_level(logging.INFO):
        MigrationExitsMixin._prune_old_kernel_builds()
    got = [(r.levelno, r.getMessage()) for r in caplog.records if r.getMessage().startswith("prune:")]
    assert got == [(level, said)]


def test_the_guest_instance_final_does_not_reach_core_for_prune(core_inproc, caplog, monkeypatch):
    from awgbot.domain.migration.exits import MigrationExitsMixin
    monkeypatch.setattr(config, "GUEST", True)
    with caplog.at_level(logging.WARNING):
        MigrationExitsMixin._prune_old_kernel_builds()
    assert core_inproc.calls == []
    assert [r.getMessage() for r in caplog.records] == [f"prune: прежние сборки не убраны: {hostfacts.GUEST_REFUSED}"]
