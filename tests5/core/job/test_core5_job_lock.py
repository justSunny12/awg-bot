"""Реестр заданий службы хоста: замок заданий (`flock` на файле, пока идёт хоть одно задание),
вход заданий (проверка владельца установки под замком реестра) и ожидание идущих при остановке.

Цена ошибки: замок, отпущенный при живом задании другого вида, — установщик из терминала
останавливает службу хоста посреди шага пакета; замок, не отпущенный после последнего, —
установка из терминала отказывает до перезапуска службы хоста; задание, начатое мимо входа, —
идёт рядом с установкой; остановка, не дождавшаяся задания, обрывает его шаг; задание,
принятое после начала остановки, обрывается выходом процесса.

Порядок пары со стороны службы хоста: сначала свой замок, потом чтение отметки установщика (у
установщика — наоборот: своя отметка, потом проба замка). Читай служба хоста отметку раньше
замка — установщик, записавший отметку между чтением и замком, видел бы замок свободным, и
оба шли бы рядом.
"""
from __future__ import annotations

import fcntl
import itertools
import logging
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


def test_the_entry_refusal_starts_nothing_and_frees_the_lock(tmp_path):
    def admit():
        raise ApiError("busy", {"why": "update"})
    jobs, path = _registry(tmp_path, admit)
    with pytest.raises(ApiError) as e:
        _held(jobs, "routeprov")
    assert e.value.data.get("why") == "update"
    assert jobs.running() == ()
    assert _free(path), "замок не отпущен после отказа входа"


def _installer(path, mark, seen):
    """Установщик посреди входа заданий: пишет свою отметку, затем пробует замок заданий."""
    def admit():
        if mark.exists():
            raise ApiError("busy", {"why": "update"})
        mark.write_text("4242", encoding="utf-8")
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen.append("free")
        except BlockingIOError:
            seen.append("held")
        finally:
            os.close(fd)
    return admit


def test_the_lock_is_taken_before_the_installer_mark_is_read(tmp_path):
    """Отметка установщика легла ровно между чтением и замком: проба установщика видит замок
    занятым — сначала замок, потом отметка."""
    seen: list[str] = []
    path, mark = tmp_path / "jobs.lock", tmp_path / "update-running"
    jobs = Jobs()
    jobs.guard(_installer(path, mark, seen), lock=str(path))
    job, go = _held(jobs, "routeprov")
    try:
        assert seen == ["held"], "проба установщика видела замок свободным, а задание пошло"
    finally:
        _end(jobs, job, go)


def test_a_refused_entry_beside_a_running_job_keeps_the_lock(tmp_path):
    refuse = threading.Event()

    def admit():
        if refuse.is_set():
            raise ApiError("failed", {"why": "read"})
    jobs, path = _registry(tmp_path, admit)
    first, go = _held(jobs, "routeprov")
    refuse.set()
    with pytest.raises(ApiError) as e:
        _held(jobs, "sshdport")
    assert (e.value.name, e.value.data.get("why")) == ("failed", "read")
    assert not _free(path), "отказ второго задания отпустил замок идущего"
    _end(jobs, first, go)
    assert _free(path)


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


class _Waits(logging.Handler):
    """Строка журнала «остановка ждёт задания» — событием: остановка уже закрыла приём."""

    def __init__(self) -> None:
        super().__init__()
        self.seen = threading.Event()

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage().startswith("остановка ждёт задания"):
            self.seen.set()


def test_after_drain_begins_no_job_starts_and_the_running_one_is_awaited(tmp_path):
    jobs, path = _registry(tmp_path)
    job, go = _held(jobs, "routeprov")
    waits = _Waits()
    logger = logging.getLogger("awgbot.core")
    logger.addHandler(waits)
    level = logger.level
    logger.setLevel(logging.INFO)
    try:
        drained = threading.Event()
        threading.Thread(target=lambda: (jobs.drain(), drained.set()), daemon=True).start()
        assert waits.seen.wait(WAIT_S), "остановка не дошла до ожидания заданий"
        with pytest.raises(ApiError) as e:
            _held(jobs, "sshdport")
        assert (e.value.name, e.value.data.get("why")) == ("busy", "update"), e.value
        assert [j.kind for j in jobs.running()] == ["routeprov"]
        assert not drained.is_set()
        go.set()
        assert drained.wait(WAIT_S), "остановка не дождалась конца задания"
        assert _free(path)
    finally:
        go.set()
        logger.removeHandler(waits)
        logger.setLevel(level)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_job_leaving_by_system_exit_ends_frees_the_lock_and_lets_drain_return(tmp_path):
    jobs, path = _registry(tmp_path)
    go = threading.Event()

    def run():
        go.wait(WAIT_S)
        raise SystemExit(3)
    job = jobs.start("routeprov", run)
    workers = [t for t in threading.enumerate() if t.name == "core-job-routeprov"]
    drained = threading.Event()
    threading.Thread(target=lambda: (jobs.drain(), drained.set()), daemon=True).start()
    go.set()
    assert drained.wait(WAIT_S), "остановка повисла на задании, вышедшем мимо исхода"
    for t in workers:                            # выход потока — внутри теста: его SystemExit не уходит соседу
        t.join(WAIT_S)
    ran = jobs.wait(job, 0).ran
    assert ran is not None and (ran.end, ran.why) == ("refused", "unknown"), ran
    assert _free(path)
