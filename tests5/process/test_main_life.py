"""Вход процесса агента: расписания по файлам настроек, остановка во время старта, отпечаток поставки до работы,
метка установки по исходу шага первого старта, отказы службы хоста, сокет без пользователя бота, сигнал → код 0.

Служба хоста — как в `test_main_start`: вход её дождался, клиент к ней — с лежащим сокетом.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.agent import main, roles, serve as agent_serve
from awgbot.agent.backups import model as backups_model
from awgbot.agent.gw.join import finish as join_finish
from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.conf import Files
from awgbot.agent.settings import model as settings_model
from awgbot.agent.traffic import model as traffic_model
from awgbot.proto import hello
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.fds import Cred
from awgbot.proto.transport.local import connect_unix
from tests5.process._agent import Journal, conf_of, exit_held, host_reached, until, watchers_alive
from tests5.process.test_main_start import _refusing, _up
from tests5.roles._make import LIMIT_S

OTHER = os.getuid() + 1


def _cores(monkeypatch: pytest.MonkeyPatch) -> list:
    """Ядра процесса, которые открыл вход (по одному на `serve`)."""
    got: list = []
    real = main._open

    def opened(conf):
        got.append(real(conf))
        return got[-1]
    monkeypatch.setattr(main, "_open", opened)
    return got


async def _down(stop: asyncio.Event, task: asyncio.Task) -> None:
    stop.set()
    await asyncio.wait_for(task, 3 * main.TASK_STOP_S)


# ── расписания ───────────────────────────────────────────────────────────────

async def test_the_schedules_follow_the_settings_files_from_the_first_start(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    cores = _cores(monkeypatch)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=OTHER)
    files = Files(conf.etc)
    files.declare(settings_model.collect(tuple(d.model for d in roles.defs("server"))))
    for decl, value in ((traffic_model.RESET_DAY, 9), (traffic_model.RESET_HOUR, 7), (backups_model.HOUR, 5),
                        (traffic_model.POLL_MINUTES, 17), (settings_model.MONITOR_MINUTES, 11)):
        files.put(decl, value)
    stop, task = await _up(conf, journal)
    try:
        real = cores[0].sched._engine._real
        month, backup = str(real.get_job("traffic.month").trigger), str(real.get_job("backups.monthly").trigger)
        assert "day='9'" in month and "hour='7'" in month, month
        assert "hour='5'" in backup, backup
        assert real.get_job("traffic.poll").trigger.interval == timedelta(minutes=17)
        assert real.get_job("kernel.monitor").trigger.interval == timedelta(minutes=11)
    finally:
        await _down(stop, task)


def test_a_run_of_the_engine_leaves_no_info_lines_of_its_library(caplog):
    lib = logging.getLogger("apscheduler")
    level = lib.level                                        # вход, позванный другим тестом, уровень уже ставил
    ran = threading.Event()
    engine = main._Engine(lambda: timezone.utc)
    try:
        lib.setLevel(logging.NOTSET)
        caplog.set_level(logging.INFO)
        assert logging.getLogger("apscheduler.executors.default").isEnabledFor(logging.INFO)
        main._journal()
        engine.start()
        # такт — как ставит продукт: повторяемое задание; разовое снимается потоком исполнителя после хода, и
        # остановка, поставившая состояние до его замка, роняет этот поток (JobLookupError)
        engine.add_job(ran.set, "interval", seconds=3600, next_run_time=datetime.now(timezone.utc), id="DUMMY.job",
                       name="DUMMY.job", coalesce=True, max_instances=1, replace_existing=True)
        assert ran.wait(LIMIT_S), "ход исполнителя не случился"
        engine.shutdown(wait=True)
    finally:
        lib.setLevel(level)
    noisy = [r for r in caplog.records if r.name.startswith("apscheduler") and r.levelno < logging.WARNING]
    assert noisy == [], "исполнитель расписания пишет строки на каждый ход"


# ── старт и остановка ────────────────────────────────────────────────────────

async def test_a_signal_during_the_start_steps_raises_neither_the_socket_nor_the_ticks(tmp_path, sockdir,
                                                                                      monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=OTHER)
    stop = asyncio.Event()
    real = main._steps

    async def steps(built, *, after_listen):
        got = await real(built, after_listen=after_listen)
        stop.set()
        return got
    monkeypatch.setattr(main, "_steps", steps)
    await asyncio.wait_for(main.serve(conf, stop), 3 * main.TASK_STOP_S)
    assert not journal.has("listener", "start") and not os.path.lexists(conf.sock)
    assert not journal.has("sched", "Scheduler.start") and not journal.has("remarks", "")
    assert journal.stops() == ["HostClient.close", "Kernel.close"], journal.lines


async def test_the_fingerprint_of_the_build_is_taken_before_the_database_opens(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    real_print, real_open = hello.fingerprint, main._open

    def fingerprint(*a):
        journal.note("fingerprint", "")
        return real_print(*a)

    def opened(conf):
        journal.note("open", "")
        return real_open(conf)
    monkeypatch.setattr(hello, "fingerprint", fingerprint)
    monkeypatch.setattr(main, "_open", opened)
    stop, task = await _up(conf_of(tmp_path, sockdir, "server", bot_uid=OTHER), journal)
    await _down(stop, task)
    assert journal.index("fingerprint", "") < journal.index("open", "")


async def test_a_refusal_of_the_engine_still_stops_the_tasks(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)

    def refused(self):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(main._Engine, "start", refused)
    with pytest.raises(RuntimeError):
        await main.serve(conf_of(tmp_path, sockdir, "server", bot_uid=OTHER), asyncio.Event())
    assert journal.stops()[0] == "Scheduler.stop", journal.lines
    await until(lambda: not watchers_alive(), "остановка наблюдателя настроек")


def test_a_signal_stops_the_process_with_code_0(monkeypatch):
    exit_held(monkeypatch)
    monkeypatch.setenv("AWG_AGENT_ROLE", "server")
    monkeypatch.setenv("AWG_AGENT_BOT_UID", str(OTHER))
    seen: list[bool] = []

    async def held(conf, stop, **kw):
        os.kill(os.getpid(), signal.SIGTERM)
        await stop.wait()
        seen.append(True)
    monkeypatch.setattr(main, "serve", held)
    assert main.main() == 0 and seen == [True]


# ── метка установки ──────────────────────────────────────────────────────────

def _first_starts(monkeypatch: pytest.MonkeyPatch, *, fails: bool = False) -> list[int]:
    """Сколько раз шаг первого старта увидел свежую установку; `fails` — его запись отказывает."""
    seen: list[int] = []
    real = join_finish.note_first_start

    def note(ctx):
        seen.append(1)
        if fails:
            raise RuntimeError("DUMMY")
        real(ctx)
    monkeypatch.setattr(join_finish, "note_first_start", note)
    return seen


async def test_a_failed_first_start_step_leaves_the_install_mark_for_the_next_start(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    seen = _first_starts(monkeypatch, fails=True)
    conf = conf_of(tmp_path, sockdir, "gateway", bot_uid=OTHER)
    (conf.data / main.FRESH).write_text("")
    stop, task = await _up(conf, journal)
    await _down(stop, task)
    assert seen == [1]
    assert (conf.data / main.FRESH).exists(), "метка снята, хотя шаг первого старта не прошёл"


async def test_a_failed_step_that_does_not_read_the_mark_does_not_hold_it(tmp_path, sockdir, monkeypatch):
    """Метку держит только отказ шага с `fresh`: упал другой шаг старта — метка снята, первый старт отмечен."""
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    seen = _first_starts(monkeypatch)

    def resume(ctx, wake):
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(join_finish, "resume", resume)
    conf = conf_of(tmp_path, sockdir, "gateway", bot_uid=OTHER)
    (conf.data / main.FRESH).write_text("")
    stop, task = await _up(conf, journal)
    await _down(stop, task)
    assert seen == [1]
    assert not (conf.data / main.FRESH).exists(), "метку удержал отказ шага, который её не читает"


async def test_an_install_mark_over_an_existing_base_is_taken_by_the_first_start_step(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    conf = conf_of(tmp_path, sockdir, "gateway", bot_uid=OTHER)
    stop, task = await _up(conf, journal)                   # база создана прежним стартом
    await _down(stop, task)
    assert (conf.data / main.DB_FILE).exists()
    seen = _first_starts(monkeypatch)
    (conf.data / main.FRESH).write_text("")
    journal.lines.clear()                                     # старт планировщика ждётся заново
    stop, task = await _up(conf, journal)
    await _down(stop, task)
    assert seen == [1], "шаг первого старта не увидел метку над прежней базой"
    assert not (conf.data / main.FRESH).exists()


# ── служба хоста ─────────────────────────────────────────────────────────────

async def test_each_os_reason_of_the_wait_is_its_own_line(monkeypatch, caplog):
    def refused(text):
        return RemoteError("unavailable", {"why": "connect", "os": text}, via="core")
    calls = iter([refused("DUMMY-13"), refused("DUMMY-13"), refused("DUMMY-2"), None])

    def greet(path):
        e = next(calls)
        if e is not None:
            raise e
    _refusing(monkeypatch, [])
    monkeypatch.setattr(main, "_greet", greet)
    assert await main._reach("/x/core.sock", asyncio.Event())
    told = [r.getMessage() for r in caplog.records if r.name == main.log.name and r.levelname == "WARNING"]
    assert len(told) == 2 and "DUMMY-13" in told[0] and "DUMMY-2" in told[1], told


def test_a_host_service_that_bars_the_agent_is_code_1_in_one_line(tmp_path, monkeypatch, capsys):
    exit_held(monkeypatch)
    for d in ("data", "etc/agent"):
        (tmp_path / d).mkdir(parents=True)
    for key, value in (("ROLE", "server"), ("BOT_UID", str(OTHER)), ("DATA", str(tmp_path / "data")),
                       ("ETC", str(tmp_path / "etc")), ("CORE_SOCK", "/nonexistent/core.sock")):
        monkeypatch.setenv(f"AWG_AGENT_{key}", value)

    def greet(path):
        raise RemoteError("denied", {"why": "part"}, via="core")
    monkeypatch.setattr(main, "_greet", greet)
    assert main.main() == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("[awg-agent] ") and "denied" in err[0], err


async def test_a_refused_database_is_one_line_not_two(tmp_path, sockdir, monkeypatch, caplog):
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=OTHER)
    con = sqlite3.connect(conf.data / main.DB_FILE)
    con.execute(f"CREATE TABLE {migrate.ANCHOR_TABLE} (id INTEGER)")
    con.commit()
    con.close()
    with pytest.raises(main.NotUp):
        await main.serve(conf, asyncio.Event())
    assert not [r for r in caplog.records if r.name == main.log.name and r.levelno >= logging.ERROR]


# ── сокет без пользователя бота ──────────────────────────────────────────────

def test_without_a_bot_user_no_uid_is_the_bot():
    of = agent_serve.classify(None)
    assert of(Cred(uid=2 ** 32 - 1, gid=0)) is None, "uid «нет такого» получил класс бота"
    assert of(Cred(uid=OTHER, gid=0)) is None
    assert of(Cred(uid=0, gid=0)) == "cli"


async def test_without_a_bot_user_a_bot_connection_gets_no_hello(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=None)
    stop, task = await _up(conf, journal)
    try:
        peer, reading = await connect_unix(conf.sock, part="bot", via=agent_serve.PART)
        with pytest.raises((RemoteError, OSError, EOFError)):
            await asyncio.wait_for(peer.hello(), LIMIT_S)
        peer.shut()
        await asyncio.gather(reading, return_exceptions=True)
    finally:
        await _down(stop, task)

