"""Подставной исполнитель зоны (`ZoneRunner`) для сборки службы хоста гостя.

Цена ошибки: исполнитель, который запускает программу вне перечня зоны или отвечает на срок
пустым выводом, проверяет сборку гостя не по договору `ZoneRunner` (`PermissionError`,
`TimeoutError`) — и тело, глотающее эти отказы, проходит.
"""
from __future__ import annotations

import pytest

from tests5.kit.core.zone import FakeZoneRunner


def test_a_listed_program_answers_by_the_rules_of_the_system(core_system, core_zone):
    core_system.program("awg", out="IFACE\n", code=0, args=["show"], install=False)
    done = core_zone.run(["awg", "show", "awg0", "dump"], timeout=5)
    assert (done.code, done.out, done.err) == (0, b"IFACE\n", b"")
    [call] = core_system.calls("awg")
    assert call.argv == ("awg", "show", "awg0", "dump") and call.cwd == "zone"


def test_stdin_is_journaled(core_system, core_zone):
    core_zone.run(["nft", "-f", "-"], timeout=5, stdin=b"table inet z {}\n")
    assert core_system.calls("nft")[0].stdin == b"table inet z {}\n"


@pytest.mark.parametrize("argv", [["systemctl", "restart", "x"], ["awg-quick", "up", "awg0"], []])
def test_a_program_off_the_zone_list_is_a_permission_error(core_system, core_zone, argv):
    with pytest.raises(PermissionError):
        core_zone.run(argv, timeout=5)
    assert core_system.calls() == []


@pytest.mark.parametrize("kw", [dict(hang=True), dict(gate="never"), dict(delay=10.0)])
def test_a_program_that_outlives_its_term_is_a_timeout_error_at_once(core_system, core_zone, kw):
    core_system.program("ping", install=False, **kw)
    with pytest.raises(TimeoutError):
        core_zone.run(["ping", "-c", "1", "192.0.2.1"], timeout=1.0)
    assert core_zone.timeouts == [1.0]


def test_a_narrower_list_is_honoured(core_system):
    runner = FakeZoneRunner(core_system, programs={"ip"})
    runner.run(["ip", "link"], timeout=5)
    with pytest.raises(PermissionError):
        runner.run(["awg", "show"], timeout=5)
