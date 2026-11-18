"""Хост сборки гостевой зоны (`core/os/zonehost.py`): программы — только исполнителем зоны,
его отказы — отказами той же формы, что у хоста сервера.

Модуль службы хоста не знает, в какой он сборке: срок, отказ перечня и код программы
исполнителя зоны обязаны прийти к нему теми же `unavailable{program}` и `failed{timeout |
exit}`, что на хосте. Операции модулей над зоной (`iface`, `fw`, `route`) проверяют это и
через сборку гостя — тестами своих модулей.

Цена ошибки: `TimeoutError` исполнителя, ушедший мимо договора, — операция гостя падает
сбоем вместо отказа, и сторона хоста агента не различает «не ответила» и «сломалась»;
программа вне перечня, принятая за отказ кода, — гость считает, что программа есть.
"""
from __future__ import annotations

import pytest

from awgbot.core.os.zonehost import ZoneHost
from awgbot.proto.errors import ApiError

from tests5.kit.core import outcome
from tests5.kit.core.zone import FakeZoneRunner


def _refused(fn, *args, **kwargs):
    with pytest.raises(ApiError) as e:
        fn(*args, **kwargs)
    outcome.check_refusal(e.value)
    return e.value


def test_a_program_of_the_zone_that_outlives_its_term_is_a_refusal_not_a_hang(core_system, core_zone):
    core_system.program("awg", hang=True, install=False)
    err = _refused(ZoneHost(core_zone).run, ["awg", "show", "awg0"], timeout=5.0)
    outcome.assert_refusal(err, "failed", "timeout", program="awg")
    assert core_zone.timeouts == [5.0], "срок не дошёл до исполнителя зоны"


def test_a_program_off_the_list_of_the_zone_is_unavailable_and_never_runs(core_system):
    runner = FakeZoneRunner(core_system, programs={"ip"})
    err = _refused(ZoneHost(runner).run, ["awg", "show", "awg0"], timeout=5.0)
    outcome.assert_refusal(err, "unavailable", "program", program="awg")
    assert core_system.calls() == []


def test_a_code_the_caller_does_not_take_is_failed_exit_with_the_text(core_system, core_zone):
    core_system.program("ip", code=2, err="Cannot find device \"awg0\"\n", install=False)
    err = _refused(ZoneHost(core_zone).run, ["ip", "link", "show", "awg0"], timeout=5.0)
    outcome.assert_refusal(err, "failed", "exit", program="ip", code=2)
    assert "Cannot find device" in str(err.data.get("detail"))


def test_an_answer_comes_back_with_its_code_and_output(core_system, core_zone):
    core_system.program("ip", out="1: lo: <LOOPBACK>\n", code=0, install=False)
    done = ZoneHost(core_zone).run(["ip", "link"], timeout=5.0, stdin=b"DUMMY")
    assert (done.code, done.out) == (0, "1: lo: <LOOPBACK>\n")
    [call] = core_system.calls("ip")
    assert call.cwd == "zone" and call.stdin == b"DUMMY"


def test_an_environment_for_a_program_of_the_zone_is_a_mistake_of_the_caller(core_zone):
    """Исполнитель зоны окружения не принимает: модуль, которому оно нужно, в зоне не исполняется."""
    with pytest.raises(ValueError):
        ZoneHost(core_zone).run(["ip", "link"], timeout=5.0, env={"X": "1"})
