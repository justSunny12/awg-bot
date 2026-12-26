"""Замок обвязки шлюза (`core/os/applylock.py`): транзакция, которую не довели до конца (агент оборвался между
шагами), держит замок не дольше предельного срока удержания — по его истечении замок свободен и для скрипта
обвязки, и для следующей транзакции.

Цена ошибки: обвязка шлюза занята до перезапуска службы хоста — конфиг линка, сопряжение и правки строк юнита
получают `busy`, и шлюз не принимает настроек сервера.
"""
from __future__ import annotations

import fcntl
import logging
import os
import time

import pytest

from awgbot.core.os import applylock
from awgbot.core.os.applylock import ApplyLock

LIMIT_S = 20.0                       # потолок ожидания события в тесте
HOLD_S = 0.2                         # предельный срок удержания в тесте


@pytest.fixture()
def path(tmp_path):
    return str(tmp_path / "awg-gw-apply.lock")


def _until(cond) -> bool:
    """Ждать, пока условие станет истинным, — не дольше `LIMIT_S`."""
    end = time.monotonic() + LIMIT_S
    while not cond():
        if time.monotonic() >= end:
            return False
        time.sleep(0.01)
    return True


def _free_for_others(path: str) -> bool:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def test_a_transaction_left_unfinished_lets_the_lock_go_after_the_hold_limit(path, monkeypatch, caplog):
    monkeypatch.setattr(applylock, "HOLD_MAX_S", HOLD_S)
    caplog.set_level(logging.WARNING, logger="awgbot.core")
    lock = ApplyLock(path)
    lock.hold(0)
    assert lock.held and not _free_for_others(path)
    assert _until(lambda: not lock.held), "незавершённая транзакция держит замок дольше предельного срока"
    assert _free_for_others(path), "flock остался взят после истечения срока удержания"
    monkeypatch.setattr(applylock, "HOLD_MAX_S", 900.0)     # следующей транзакции — обычный срок
    lock.hold(0)                                     # следующая транзакция берёт замок
    assert lock.held
    assert lock.release() is True
    told = [r for r in caplog.records if r.name == "awgbot.core" and r.levelno == logging.WARNING]
    assert len(told) == 1, [r.getMessage() for r in caplog.records]
