"""Реестр заданий службы хоста: замок заданий (`flock` на файле, пока идёт хоть одно задание),
вход заданий (проверка владельца установки под замком реестра) и ожидание идущих при остановке.

Цена ошибки: замок, отпущенный при живом задании другого вида, — установщик из терминала
останавливает службу хоста посреди шага пакета; замок, не отпущенный после последнего, —
установка из терминала отказывает до перезапуска службы хоста; задание, начатое мимо входа, —
идёт рядом с установкой; остановка, не дождавшаяся задания, обрывает его шаг.
"""
from __future__ import annotations

import fcntl
import itertools
import os
import stat
import threading

import pytest

from awgbot.core.model import Ran
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.proto.errors import ApiError

WAIT_S = 30


def _registry(tmp_path, admit=lambda: None, **kw):
    jobs = Jobs(**kw)
    path = tmp_path / "jobs.lock"
    jobs.guard(admit, lock=str(path))
    return jobs, path


def _held(jobs, kind):
    """Задание вида `kind`, которое держится событием; ответ — номер и событие конца."""
    go = threading.Event()

    def run():
        go.wait(WAIT_S)
        return Outcome(Ran("ok", how="done"))
    return jobs.start(kind, run), go


def _end(jobs, job, go):
    go.set()
    assert jobs.wait(job, WAIT_S).ran is not None


def _free(path) -> bool:
    """Проба установщика: второй дескриптор берёт `flock` без ожидания."""
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def test_the_lock_is_held_while_any_job_runs_and_freed_after_the_last(tmp_path):
    jobs, path = _registry(tmp_path)
    first, go1 = _held(jobs, "routeprov")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not _free(path)
    second, go2 = _held(jobs, "sshdport")
    _end(jobs, first, go1)
    assert not _free(path), "замок отпущен при живом задании другого вида"
    _end(jobs, second, go2)
    assert _free(path), "замок не отпущен после последнего задания"
    third, go3 = _held(jobs, "lanlists")
    assert not _free(path), "замок не взят заново на следующем задании"
    _end(jobs, third, go3)


def test_a_lock_taken_by_the_installer_probe_refuses_the_job(tmp_path):
    ticks = itertools.count(0, 10)
    jobs, path = _registry(tmp_path, clock=lambda: float(next(ticks)))
    path.touch(mode=0o600)
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ApiError) as e:
            _held(jobs, "routeprov")
        assert (e.value.name, e.value.data.get("why")) == ("busy", "update"), e.value
        assert jobs.running() == ()
    finally:
        os.close(fd)


def test_the_entry_refusal_starts_nothing_and_takes_no_lock(tmp_path):
    def admit():
        raise ApiError("busy", {"why": "update"})
    jobs, path = _registry(tmp_path, admit)
    with pytest.raises(ApiError) as e:
        _held(jobs, "routeprov")
    assert e.value.data.get("why") == "update"
    assert jobs.running() == ()
    assert not path.exists() or _free(path)


def test_drain_returns_once_the_running_jobs_are_over(tmp_path):
    jobs, path = _registry(tmp_path)
    job, go = _held(jobs, "routeprov")
    drained = threading.Event()
    t = threading.Thread(target=lambda: (jobs.drain(), drained.set()), daemon=True)
    t.start()
    assert not drained.is_set()
    go.set()
    assert drained.wait(WAIT_S), "остановка не дождалась конца задания"
    assert jobs.wait(job, 0).ran is not None and _free(path)


def test_drain_without_jobs_returns_at_once(tmp_path):
    jobs, _path = _registry(tmp_path)
    jobs.drain()
