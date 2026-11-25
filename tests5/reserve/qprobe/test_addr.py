"""Подстановка адреса второй стороны в конечную точку своего зонда.

Цена ошибки: вторая сторона сменила адрес, свой зонд стучится на прежний, и кандидат забирает пользователей живого
сервера; подстановка, на которую зонд не ответил, держится вечно либо ставится заново на каждом такте; державшийся
адрес снимается по сроку пробы, и зонд мигает между адресами.
"""
from __future__ import annotations

import logging
from typing import Callable

import pytest

from awgbot.agent.reserve.quorum.probe_addr import ProbeAddr
from awgbot.common import srvaddr
from tests5.kit import FakeClock

LOGGER = "awgbot.agent.reserve"
NAME = "awgqbh"
TWIN = "awgqar"
HOST = "198.51.100.7"
EP = f"{HOST}:51820"
NEW = "203.0.113.9"
OTHER = "203.0.113.44"
SUB = f"{NEW}:51820"


class Fresh:
    """Адрес второй стороны по линку пары: значение, отказ и счёт вызовов — под рукой теста."""

    def __init__(self, value: str | None) -> None:
        self.value = value
        self.fail = False
        self.calls = 0

    def __call__(self) -> str | None:
        self.calls += 1
        if self.fail:
            raise RuntimeError("DUMMY")
        return self.value


class Rig:
    def __init__(self, fresh: str | None = NEW) -> None:
        self.clock = FakeClock()
        self.fresh = Fresh(fresh)
        self.addr = ProbeAddr(self.fresh, self.clock.monotonic)

    def ask(self, view: str = "uns", name: str = NAME, endpoint: str = EP) -> str:
        return self.addr.endpoint(name, endpoint, view)

    def later(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)


@pytest.fixture
def lines(caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)

    def codes() -> list[str]:
        return [str(r.args[0]) for r in caplog.records if r.name == LOGGER and r.args]
    codes.records = caplog.records                       # type: ignore[attr-defined]
    return codes


# ── подстановки нет ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("view", ["sus", "uns"])
def test_a_blind_probe_goes_to_the_fresh_address_with_its_port(view, lines):
    rig = Rig()
    assert rig.ask(view) == SUB
    assert rig.ask(view, endpoint=EP) == SUB
    assert lines() == ["probe_addr_try"]


def test_the_port_of_the_endpoint_is_kept():
    rig = Rig()
    assert rig.ask(endpoint=f"{HOST}:47999") == f"{NEW}:47999"


@pytest.mark.parametrize("view", ["see", "new", "held"])
def test_a_probe_that_is_not_blind_keeps_the_recorded_address(view, lines):
    rig = Rig()
    assert rig.ask(view) == EP
    assert lines() == []


def test_no_fresh_address_keeps_the_recorded_one():
    assert Rig(None).ask() == EP


def test_a_fresh_address_equal_to_the_recorded_one_changes_nothing(lines):
    assert Rig(HOST).ask() == EP
    assert lines() == []


@pytest.mark.parametrize("fresh", ["127.0.0.1", "0.0.0.0", "224.0.0.1", "240.0.0.1", "DUMMY", "2001:db8::1"])
def test_a_fresh_address_that_is_not_unicast_is_not_put(fresh, lines):
    assert Rig(fresh).ask() == EP
    assert lines() == []


def test_a_failing_fresh_source_is_no_address():
    rig = Rig()
    rig.fresh.fail = True
    assert rig.ask() == EP
    rig.fresh.fail = False
    assert rig.ask() == SUB


def test_an_endpoint_without_a_port_is_left_as_it_is_and_touches_nothing(lines):
    rig = Rig()
    assert rig.ask(endpoint=HOST) == HOST
    assert rig.ask(endpoint="") == ""
    assert rig.fresh.calls == 0 and lines() == []
    assert rig.ask() == SUB, "вызов без порта оставил след в памяти"


# ── подстановка стоит ────────────────────────────────────────────────────────

@pytest.mark.parametrize("view", ["sus", "uns", "new", "held"])
def test_a_standing_substitution_is_answered_while_the_probe_waits(view):
    rig = Rig()
    rig.ask()
    assert rig.ask(view) == SUB


def test_the_recorded_address_catching_up_takes_the_substitution_off(lines):
    rig = Rig()
    rig.ask()
    assert rig.ask(endpoint=SUB) == SUB
    # снята без отметки попытки: прежний записанный адрес — и тот же свежий ставится сразу
    assert rig.ask() == SUB
    assert lines() == ["probe_addr_try", "probe_addr_try"]


def test_an_answer_of_the_probe_makes_the_substitution_kept_once(lines):
    rig = Rig()
    rig.ask()
    assert rig.ask("see") == SUB
    assert rig.ask("see") == SUB
    assert lines() == ["probe_addr_try", "probe_addr_keep"]


def test_a_substitution_without_an_answer_is_taken_off_exactly_at_the_probe_term(lines):
    rig = Rig()
    rig.ask()
    rig.later(srvaddr.PROBE_S - 1)
    assert rig.ask() == SUB
    rig.later(1)
    assert rig.ask() == EP
    assert lines() == ["probe_addr_try", "probe_addr_back"]


def test_the_same_address_is_tried_again_exactly_at_the_retry_term(lines):
    rig = Rig()
    rig.ask()
    rig.later(srvaddr.PROBE_S)
    assert rig.ask() == EP
    assert rig.ask() == EP
    rig.later(srvaddr.RETRY_S - 1)
    assert rig.ask() == EP
    rig.later(1)
    assert rig.ask() == SUB
    assert lines() == ["probe_addr_try", "probe_addr_back", "probe_addr_try"]


def test_another_address_after_a_failed_one_is_tried_at_once():
    rig = Rig()
    rig.ask()
    rig.later(srvaddr.PROBE_S)
    assert rig.ask() == EP
    rig.fresh.value = OTHER
    assert rig.ask() == f"{OTHER}:51820"


def test_a_kept_substitution_outlives_the_probe_term(lines):
    rig = Rig()
    rig.ask()
    rig.ask("see")
    rig.later(srvaddr.PROBE_S * 3)
    assert rig.ask("see") == SUB
    assert rig.ask("uns") == SUB
    assert "probe_addr_back" not in lines()


def test_an_answer_at_the_very_term_keeps_the_substitution():
    rig = Rig()
    rig.ask()
    rig.later(srvaddr.PROBE_S)
    assert rig.ask("see") == SUB


# ── державшийся адрес замолчал ───────────────────────────────────────────────

def _kept(rig: Rig) -> None:
    rig.ask()
    rig.ask("see")


def test_a_kept_address_gone_silent_gives_way_to_another_fresh_one(lines):
    rig = Rig()
    _kept(rig)
    rig.fresh.value = OTHER
    assert rig.ask("uns") == f"{OTHER}:51820"
    assert lines() == ["probe_addr_try", "probe_addr_keep", "probe_addr_try"]
    # прежний адрес снят без отметки попытки: когда новый не ответит, прежний ставится сразу
    rig.fresh.value = NEW
    rig.later(srvaddr.PROBE_S)
    assert rig.ask("uns") == EP
    assert rig.ask("uns") == SUB


def test_a_kept_address_gone_silent_with_the_recorded_one_fresh_goes_back():
    rig = Rig()
    _kept(rig)
    rig.fresh.value = HOST
    assert rig.ask("uns") == EP


def test_a_substitution_not_yet_kept_does_not_give_way():
    rig = Rig()
    rig.ask()
    rig.fresh.value = OTHER
    assert rig.ask("uns") == SUB


@pytest.mark.parametrize("view", ["see", "new", "held"])
def test_a_kept_substitution_of_a_probe_that_is_not_blind_does_not_give_way(view):
    rig = Rig()
    _kept(rig)
    rig.fresh.value = OTHER
    assert rig.ask(view) == SUB


def test_a_kept_substitution_stands_when_no_fresh_address_is_seen():
    rig = Rig()
    _kept(rig)
    rig.fresh.value = None
    assert rig.ask("uns") == SUB
    rig.fresh.fail = True
    assert rig.ask("uns") == SUB


def test_a_kept_substitution_stands_when_the_fresh_address_is_its_own():
    rig = Rig()
    _kept(rig)
    assert rig.ask("uns") == SUB
    assert rig.ask("sus") == SUB


# ── память ───────────────────────────────────────────────────────────────────

def test_two_probe_interfaces_do_not_share_substitutions_and_marks():
    rig = Rig()
    assert rig.ask(name=NAME) == SUB
    assert rig.ask("see", name=TWIN) == EP, "подстановка одного зонда отдана другому"
    rig.later(srvaddr.PROBE_S)
    assert rig.ask(name=NAME) == EP
    assert rig.ask(name=TWIN) == SUB, "отметка попытки одного зонда запретила адрес другому"


def test_reset_drops_substitutions_and_marks():
    rig = Rig()
    rig.ask()
    rig.addr.reset()
    assert rig.ask("see") == EP, "подстановка пережила пару"
    rig.ask()
    rig.later(srvaddr.PROBE_S)
    assert rig.ask() == EP
    rig.addr.reset()
    assert rig.ask() == SUB, "отметка попытки пережила пару"


def test_log_lines_carry_codes_the_interface_and_the_address_but_not_the_endpoint(lines):
    rig = Rig()
    rig.ask()
    rig.ask("see")
    other = Rig()
    other.ask()
    other.later(srvaddr.PROBE_S)
    other.ask()
    assert lines() == ["probe_addr_try", "probe_addr_keep", "probe_addr_try", "probe_addr_back"]
    for r in lines.records:
        if r.name == LOGGER:
            assert tuple(r.args[1:]) == (NAME, NEW)
            assert EP not in r.getMessage() and SUB not in r.getMessage()


def test_each_log_line_names_the_interface_and_the_address_without_the_endpoint(
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    rig = Rig()
    rig.ask()
    rig.ask("see")
    other = Rig(OTHER)
    other.ask(name=TWIN)
    other.later(srvaddr.PROBE_S)
    other.ask(name=TWIN)
    said = [r for r in caplog.records if r.name == LOGGER]       # записи этого шага теста, а не подготовки
    assert [tuple(r.args or ()) for r in said] == [("probe_addr_try", NAME, NEW), ("probe_addr_keep", NAME, NEW),
                                                   ("probe_addr_try", TWIN, OTHER), ("probe_addr_back", TWIN, OTHER)]
    for r in said:
        assert ":51820" not in r.getMessage(), "конечная точка целиком вышла в журнал"


# ── сроки и отметки: края ────────────────────────────────────────────────────

def test_a_kept_substitution_whose_address_is_still_the_fresh_one_stays_kept(lines: Callable[[], list[str]]) -> None:
    rig = Rig()
    _kept(rig)
    assert rig.ask("uns") == SUB
    rig.later(srvaddr.PROBE_S)
    assert rig.ask("uns") == SUB, "державшаяся подстановка заведена заново и снята по сроку пробы"
    assert lines() == ["probe_addr_try", "probe_addr_keep"]


def test_the_probe_term_of_a_substitution_runs_from_its_own_start(lines: Callable[[], list[str]]) -> None:
    rig = Rig()
    rig.later(srvaddr.RETRY_S * 2)
    assert rig.ask() == SUB
    rig.later(srvaddr.PROBE_S - 1)
    assert rig.ask() == SUB, "срок пробы сочтён не от начала подстановки"
    rig.later(1)
    assert rig.ask() == EP
    assert lines() == ["probe_addr_try", "probe_addr_back"]


def test_a_second_failed_address_does_not_lift_the_wait_of_the_first() -> None:
    rig = Rig()
    rig.ask()
    rig.later(srvaddr.PROBE_S)
    assert rig.ask() == EP                               # первый адрес не ответил
    rig.fresh.value = OTHER
    assert rig.ask() == f"{OTHER}:51820"
    rig.later(srvaddr.PROBE_S)
    assert rig.ask() == EP                               # второй тоже
    rig.fresh.value = NEW
    assert rig.ask() == EP, "отметка второго адреса стёрла срок повтора первого"
    rig.later(srvaddr.RETRY_S - srvaddr.PROBE_S - 1)
    assert rig.ask() == EP
    rig.later(1)
    assert rig.ask() == SUB
