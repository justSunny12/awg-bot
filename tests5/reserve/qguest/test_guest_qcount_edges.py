"""Края счёта хозяину: «не узнать» — не сбой слова; счёт идёт после машинной части того же такта; состав без
сервера линии; сбой самого чтения счёта.

Цена ошибки: журнал гостя без состава полон строк о несказанном счёте; хозяин узнаёт счёт на такт позже; чтение
карточки падает там, где должно ответить «не узнать».
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterator

import pytest

from ._make import LOGGER, T, codes, make

FAILED = "guest_qcount_failed"


@pytest.fixture(autouse=True)
def _journal(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)


def _boom(*_args: Any, **_kw: Any) -> Any:
    raise RuntimeError("DUMMY")


@contextmanager
def _unread(rig: Any) -> Iterator[None]:
    """Проекции движка не читаются: сверка машины после слова хозяина срывается."""
    rig.engine.view = _boom
    try:
        yield
    finally:
        del rig.engine.view


def test_no_set_is_not_a_failed_word(tmp_path, caplog):
    """Цена ошибки: гость без состава каждым эпизодом пишет в журнал, что счёт хозяину не ушёл."""
    rig = make(tmp_path)
    rig.side.tick()
    rig.word()
    rig.side.tick()
    rig.word(None)
    rig.side.tick()
    rig.side.tick()
    assert rig.counts == [(0, 3, 2)] and FAILED not in codes(caplog)


def test_the_set_without_the_line_server_counts_its_voters(tmp_path, caplog):
    """Цена ошибки: из голосующих вычтен не узел лидера клона, и счёт состава без сервера линии не говорится."""
    rig = make(tmp_path).word(members=("b", "a1", "a2"))
    rig.side.tick()
    assert rig.counts == [(0, 2, 2)] and FAILED not in codes(caplog)


def test_the_set_of_the_leader_alone_has_no_voters(tmp_path):
    """Цена ошибки: порог при пустом ансамбле — ноль, и карточка хозяина показывает набранное большинство."""
    rig = make(tmp_path).word(members=("b",))
    rig.side.tick()
    assert rig.counts == [(0, 0, 1)]


def test_the_count_is_unknown_until_the_machine_is_synced_and_is_said_by_the_same_tick(tmp_path, caplog):
    """Цена ошибки: чтение счёта падает, пока машина не сверена; счёт уходит хозяину на такт позже машины."""
    rig = make(tmp_path)
    with _unread(rig):
        rig.word()
    assert rig.side.phase() == "voting" and rig.side.count() is None, "состав есть, машины ещё нет — «не узнать»"
    rig.side.tick()
    assert rig.counts == [(0, 3, 2)], "счёт говорится после машинной части того же такта"
    assert FAILED not in codes(caplog)


def test_the_count_follows_the_epoch_synced_by_the_same_tick(tmp_path):
    """Цена ошибки: после роста эпохи мимо кворума хозяин такт видит голоса прежней эпохи."""
    rig = make(tmp_path).word()
    rig.see("a")
    rig.side.tick()
    rig.journal(epoch=2)
    rig.side.tick()
    assert rig.counts == [(1, 3, 2), (0, 3, 2)]


def test_a_dropped_set_is_unknown_before_the_machine_is_dropped(tmp_path):
    """Цена ошибки: чтение карточки падает между снятым составом и сверкой машины."""
    rig = make(tmp_path).word()
    rig.side.tick()
    with _unread(rig):
        rig.word(None)
    assert rig.side.count() is None


def test_the_episode_of_failures_lasts_until_a_successful_word(tmp_path, caplog):
    """Цена ошибки: счёт, вернувшийся к уже сказанному, закрывает эпизод без слова, и тот же обрыв связи назван
    в журнале снова и снова."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.count_fail = ConnectionError("DUMMY")
    rig.see("a")
    rig.side.tick()
    rig.shift(T.yes_window_s + 1)
    rig.side.tick()
    assert rig.counts == [(0, 3, 2), (1, 3, 2)], "счёт вернулся к сказанному — слова нет"
    rig.see("a")
    rig.side.tick()
    assert rig.counts[-1] == (1, 3, 2) and len(rig.counts) == 3
    assert codes(caplog).count(FAILED) == 1


def test_a_failed_count_read_does_not_break_the_tick_and_is_named_once(tmp_path, caplog):
    """Цена ошибки: сбой чтения счёта роняет такт вместе с запасным путём сроков машины лидера."""
    rig = make(tmp_path).word()
    rig.side.count = _boom
    for _ in range(3):
        rig.side.tick()
    assert rig.counts == [] and codes(caplog).count(FAILED) == 1
    del rig.side.count
    rig.side.tick()
    assert rig.counts == [(0, 3, 2)]
