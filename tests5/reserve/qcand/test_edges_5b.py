"""Края стороны хозяина гостя (`cand_host.CandHost`): канал поднят заново либо пара удалена, пока такт читает
снимок; эпизод «слово не ушло» кончается и концом приёма; прочий отказ ввода-вывода шва — не «нет связи»."""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Callable, cast

import pytest

from awgbot.agent.reserve.quorum.cand_facts import CandCore, CandReader
from awgbot.agent.reserve.quorum.cand_host import LOG_SAY_FAILED, CandHost
from tests5.reserve.qcand._host import Stand, up
from tests5.reserve.qcand._make import inn
from tests5.reserve.qcand._side import LOGGER


class Late:
    """Читатель фактов, у которого между чтением снимка и возвратом его такту случается названное действие (раз)."""

    def __init__(self, reader: CandReader) -> None:
        self.reader = reader
        self.act: Callable[[], None] | None = None

    def core(self, cur: sqlite3.Cursor) -> CandCore:
        c = self.reader.core(cur)
        act, self.act = self.act, None
        if act is not None:
            act()
        return c


@pytest.fixture
def stand(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> Stand:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    return up(tmp_path, caplog)


def late_host(s: Stand) -> tuple[CandHost, Late]:
    late = Late(s.rig.reader)
    return CandHost(s.rig.kernel, cast(CandReader, late), s.guest), late


def test_pair_removed_while_snapshot_is_read_first_tick(stand: Stand) -> None:
    """Пара удалена, пока первый такт приёма читает снимок: снимок о прежней паре — слова нет, счёт не берётся."""
    s = stand
    host, late = late_host(s)
    late.act = host.forget
    host.tick()
    assert s.guest.tries == 0
    host.qcount(1, 3, 2)
    assert host.count() is None
    host.tick()                                          # следующий такт начинает заново
    assert s.guest.tries == 1
    host.qcount(1, 3, 2)
    assert host.count() == (1, 3, 2)
    assert not s.guest.broken


def test_pair_removed_while_snapshot_is_read_keeps_memory_empty(stand: Stand) -> None:
    """То же посреди приёма: такт, начатый до удаления пары, не возвращает «приём идёт» и сказанного не ставит."""
    s = stand
    host, late = late_host(s)
    host.tick()
    host.qcount(1, 3, 2)
    s.rig.said(s.rig.quo(port=47113))                    # слово сменилось: без удаления пары такт сказал бы его
    late.act = host.forget
    host.tick()
    assert s.guest.tries == 1 and host.count() is None
    host.qcount(2, 3, 2)
    assert host.count() is None
    s.rig.unpair()
    for _ in range(2):
        host.tick()
    assert s.guest.tries == 1 and host.count() is None
    assert not s.guest.broken


def test_hello_while_snapshot_is_read_says_once_more(stand: Stand) -> None:
    """Гость начал новую сессию канала, пока такт читает снимок: слово ему говорится заново — и ровно один раз;
    счёт прежней сессии снят."""
    s = stand
    host, late = late_host(s)
    host.tick()
    host.qcount(1, 3, 2)
    late.act = host.hello
    for _ in range(3):
        host.tick()
    assert s.guest.tries == 2 and s.guest.words[1] == s.guest.words[0]
    assert host.count() is None
    host.qcount(2, 3, 2)                                 # приём идёт: счёт новой сессии берётся
    assert host.count() == (2, 3, 2)
    assert not s.guest.broken


@pytest.mark.parametrize("fail", [OSError("DUMMY"), TimeoutError("DUMMY")])
def test_other_io_failure_of_seam_goes_out(stand: Stand, fail: BaseException) -> None:
    """«Нет связи» — только `ConnectionError`: прочий отказ ввода-вывода шва уходит вызывающему, строки «слово не
    ушло» нет, слово не сказано — следующий такт повторяет."""
    s = stand
    s.guest.fail = fail
    with pytest.raises(type(fail)):
        s.host.tick()
    assert s.guest.words == [] and s.logged(LOG_SAY_FAILED) == 0
    s.guest.fail = None
    s.tick(2)
    assert s.guest.tries == 2 and len(s.guest.words) == 1
    assert not s.guest.broken


def test_no_link_episode_ends_with_hosting(stand: Stand) -> None:
    """Гость так и не поднялся, приём кончился и начался снова: о слове, не ушедшем в новом приёме, — новая строка
    журнала."""
    s = stand
    s.guest.fail = ConnectionError("DUMMY")
    s.tick(3)
    assert s.logged(LOG_SAY_FAILED) == 1
    s.rig.inn = inn("idle")
    s.tick()
    s.rig.inn = inn("serving")
    s.tick(3)
    assert s.logged(LOG_SAY_FAILED) == 2 and s.guest.words == []
    assert not s.guest.broken
