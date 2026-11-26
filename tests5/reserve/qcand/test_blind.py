"""Слепота своего зонда: суждение `OwnEye.look` по голосующему, приёму и сроку «голосующего нет»."""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.quorum.cand_blind import OwnEye, OwnLook
from awgbot.agent.reserve.quorum.lead_moves import blind_limit
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.quorum.sock_model import OwnSeen
from awgbot.proto.types import Moment
from tests5.kit import FakeClock
from tests5.reserve.qcand._make import NOW, at

LOGGER = "awgbot.agent.reserve"
BLIND, SEES = "qcand_blind", "qcand_sees"
UP = 600
LIMIT = blind_limit(UP)
NEW = OwnLook("new", None, None, False)


def voter(view: str = "see", *, blind_s: float = 0.0, epoch: int = 4, since: Moment = NOW) -> OwnSeen:
    v: Any = view
    return OwnSeen(name=probe_iface("a", "h"), l="a", target="h", view=v, since=since, epoch=epoch, last=None,
                   blind_s=blind_s)


class Seen:
    """Подставной шов голосующих: отдаёт названного, помнит, о каком интерфейсе спросили."""

    def __init__(self) -> None:
        self.value: OwnSeen | None = None
        self.names: list[str] = []
        self.hook: Callable[[], None] | None = None

    def __call__(self, name: Any) -> OwnSeen | None:
        self.names.append(str(name))
        if self.hook is not None:
            self.hook()
        return self.value


class Rig:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.seen = Seen()
        self.eye = OwnEye(self.seen, self.clock.monotonic)

    def look(self, *, hosting: bool = False, up_s: int = UP, voter: OwnSeen | None = None) -> OwnLook:
        self.seen.value = voter
        return self.eye.look("a", hosting=hosting, up_s=up_s)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def codes(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [str(r.args[0]) for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and str(r.args[0]).startswith("qcand_")]


def test_no_side() -> None:
    rig = Rig()
    rig.seen.value = voter("uns", blind_s=LIMIT)
    assert rig.eye.look(None, hosting=False, up_s=UP) == NEW
    assert rig.eye.look(None, hosting=True, up_s=UP) == NEW
    assert rig.seen.names == []                          # без линии спрашивать не о ком


@pytest.mark.parametrize("side", ["a", "b"])
def test_voter_seeing(side: Any) -> None:
    rig = Rig()
    rig.seen.value = voter("sus", epoch=7, since=at(5))
    assert rig.eye.look(side, hosting=False, up_s=UP) == OwnLook(view="sus", since=at(5), epoch=7, blind=False)
    assert rig.seen.names == [probe_iface(side, "h")]


@pytest.mark.parametrize("up_s", [10, 600])
def test_blind_at_limit(up_s: int) -> None:
    limit = blind_limit(up_s)
    assert blind_limit(10) > 10 and blind_limit(600) == 600      # малые цифры предел не опускают ниже повторов сокета
    rig = Rig()
    assert rig.look(up_s=up_s, voter=voter("uns", blind_s=limit - 0.25)).blind is False
    assert rig.look(up_s=up_s, voter=voter("uns", blind_s=limit)).blind is True
    assert rig.look(up_s=up_s, voter=voter("uns", blind_s=limit + 30)).blind is True


def test_blind_view_is_new_keeps_since_epoch() -> None:
    rig = Rig()
    assert rig.look(voter=voter("uns", blind_s=LIMIT, epoch=9, since=at(7))) == OwnLook("new", at(7), 9, True)
    assert rig.look(voter=voter("uns", blind_s=LIMIT - 1, epoch=9, since=at(7))) == OwnLook("uns", at(7), 9, False)


def test_no_voter_blind_after_limit() -> None:
    rig = Rig()
    assert rig.look() == NEW
    rig.shift(LIMIT - 1)
    assert rig.look() == NEW                             # второй вызов срок не сдвигает
    rig.shift(1)
    assert rig.look() == OwnLook("new", None, None, True)


def test_no_voter_mark_cleared_by_voter() -> None:
    rig = Rig()
    rig.look()
    rig.shift(LIMIT - 1)
    assert rig.look(voter=voter("see")).blind is False
    rig.look()                                           # снова пропал: срок заново
    rig.shift(1)
    assert rig.look().blind is False
    rig.shift(LIMIT - 1)
    assert rig.look().blind is True


@pytest.mark.parametrize("there", [True, False])
def test_hosting_not_blind_clears_mark(there: bool) -> None:
    rig = Rig()
    rig.look()
    rig.shift(LIMIT)
    hers = voter("uns", blind_s=LIMIT * 2, epoch=3, since=at(9)) if there else None
    want = OwnLook("uns", at(9), 3, False) if there else NEW
    assert rig.look(hosting=True, voter=hers) == want    # слепой сокет при приёме — не слепота: взгляд как есть
    assert rig.look() == NEW                             # после приёма срок «голосующего нет» идёт заново
    rig.shift(LIMIT - 1)
    assert rig.look().blind is False
    rig.shift(1)
    assert rig.look().blind is True


def test_no_side_clears_mark() -> None:
    rig = Rig()
    rig.look()
    rig.shift(LIMIT)
    assert rig.eye.look(None, hosting=False, up_s=UP) == NEW
    assert rig.look() == NEW
    rig.shift(LIMIT)
    assert rig.look().blind is True


def test_log_once_per_episode(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig()
    rig.look()
    assert codes(caplog) == []
    rig.shift(LIMIT)
    for _ in range(3):
        assert rig.look().blind is True
    assert codes(caplog) == [BLIND]
    for _ in range(3):
        assert rig.look(voter=voter("see")).blind is False
    assert codes(caplog) == [BLIND, SEES]
    for _ in range(2):
        assert rig.look(voter=voter("uns", blind_s=LIMIT)).blind is True
    assert codes(caplog) == [BLIND, SEES, BLIND]
    # приём и «пары нет» отметку «сказано» не трогают: ни строки о прозрении, ни второй строки о той же слепоте
    rig.look(hosting=True, voter=voter("uns", blind_s=LIMIT))
    rig.eye.look(None, hosting=False, up_s=UP)
    assert rig.look(voter=voter("uns", blind_s=LIMIT)).blind is True
    assert codes(caplog) == [BLIND, SEES, BLIND]
    assert rig.look(voter=voter("uns")).blind is False
    assert codes(caplog) == [BLIND, SEES, BLIND, SEES]


def test_blind_since_is_the_start_of_the_last_judged_blindness() -> None:
    rig = Rig()
    assert rig.eye.blind_since() is None, "суждения ещё не было"
    rig.look(voter=voter("uns", blind_s=LIMIT - 1))
    assert rig.eye.blind_since() is None, "слеп, но не дольше предела"
    now = rig.clock.monotonic()
    rig.look(voter=voter("uns", blind_s=LIMIT + 5))
    assert rig.eye.blind_since() == now - (LIMIT + 5), "за пределом — момент начала"
    rig.look(voter=voter("see"))
    assert rig.eye.blind_since() is None, "зонд прозрел"
    rig.look(voter=voter("uns", blind_s=LIMIT))
    assert rig.eye.blind_since() == now - LIMIT
    rig.look(hosting=True, voter=voter("uns", blind_s=LIMIT * 2))
    assert rig.eye.blind_since() is None, "приём её пользователей слепотой не считается"
    rig.look(voter=voter("uns", blind_s=LIMIT))
    rig.eye.look(None, hosting=False, up_s=UP)
    assert rig.eye.blind_since() is None, "пары нет"


def test_blind_since_without_a_voter_is_when_it_went() -> None:
    rig = Rig()
    went = rig.clock.monotonic()
    rig.look()
    assert rig.eye.blind_since() is None
    rig.shift(LIMIT - 1)
    rig.look()
    assert rig.eye.blind_since() is None
    rig.shift(1)
    rig.look()
    assert rig.eye.blind_since() == went, "голосующего нет дольше предела — с момента, как его не стало"


def test_reading_blind_since_changes_neither_the_next_judgement_nor_the_journal(caplog: pytest.LogCaptureFixture) -> None:
    read, plain = Rig(), Rig()
    steps: list[tuple[float, OwnSeen | None]] = [(0, None), (LIMIT, None), (1, voter("see")), (1, None),
                                                 (LIMIT - 1, None), (1, None), (1, voter("uns", blind_s=LIMIT))]
    got: list[tuple[OwnLook, OwnLook]] = []
    for shift, hers in steps:
        plain.shift(shift)
        want = plain.look(voter=hers)
        lines = len(codes(caplog))
        read.shift(shift)
        names = len(read.seen.names)
        for _ in range(3):
            read.eye.blind_since()
        assert len(read.seen.names) == names and len(codes(caplog)) == lines, "чтение голосующего не спросило"
        got.append((read.look(voter=hers), want))
    assert all(a == b for a, b in got)
    assert codes(caplog) == [BLIND, BLIND, SEES, SEES, BLIND, BLIND]


def test_seen_called_outside_own_lock() -> None:
    rig = Rig()
    inner: list[OwnLook] = []
    # голосующий, отвечая, сам зовёт глаз: держи глаз свой замок на время вопроса — вызов бы не вернулся
    rig.seen.hook = lambda: inner.append(rig.eye.look(None, hosting=False, up_s=UP))
    done: list[OwnLook] = []
    for hosting in (False, True):
        t = threading.Thread(target=lambda h=hosting: done.append(rig.look(hosting=h)), daemon=True)
        t.start()
        t.join(5)
        assert not t.is_alive()
    assert inner == [NEW, NEW] and done == [NEW, NEW]
