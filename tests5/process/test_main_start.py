"""Вход процесса агента: порядок старта и остановки, ожидание службы хоста, отказы старта.

Порядок — по журналу входа (`_agent.Journal`): шаги старта до сокета → сокет → шаги после сокета → замечания →
планировщик; первый ход тактов `at_start` — после всех шагов старта; остановка — в обратном порядке. Служба хоста
здесь — клиент, у которого сокет лежит (вход её дождался): шаги старта, которым она нужна, отказывают и идут дальше,
как на хосте с лежащей службой хоста.
"""
from __future__ import annotations

import asyncio
import os
import sqlite3

import pytest

from awgbot.agent import main
from awgbot.agent.kernel import migrate
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.users import starts as users_starts
from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError
from tests5.process._agent import Journal, conf_of, exit_held, host_reached, until
from tests5.roles._make import watchers_alive

ROLES = ("server", "gateway")
SERVER_AT_START = ("routing.sync", "slots.lanmap", "slots.smb")


async def _up(conf: main.Settings, journal: Journal) -> tuple[asyncio.Event, asyncio.Task[None]]:
    stop = asyncio.Event()
    task = asyncio.ensure_future(main.serve(conf, stop))
    await until(lambda: journal.has("sched", "Scheduler.start") or task.done(), "старт планировщика")
    if task.done():
        task.result()
    return stop, task


@pytest.mark.parametrize("role", ROLES)
async def test_the_start_goes_in_order_and_the_stop_goes_back(role, tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    conf = conf_of(tmp_path, sockdir, role, bot_uid=os.getuid() + 1)
    stop, task = await _up(conf, journal)
    order = [journal.index("starts", "before_listen"), journal.index("listener", "start"),
             journal.index("starts", "after_listen"), journal.index("remarks", ""),
             journal.index("sched", "Scheduler.start")]
    assert order == sorted(order), journal.lines
    assert os.path.exists(conf.sock)
    await until(lambda: bool(watchers_alive()), "наблюдатель настроек")
    stop.set()
    await asyncio.wait_for(task, 3 * main.TASK_STOP_S)
    expected = ["Scheduler.stop", "listener"]
    if role == "server":
        expected.append("Seat.drain")
    assert journal.stops() == expected + ["HostClient.close", "Kernel.close"], journal.lines
    assert not os.path.exists(conf.sock), "сокет агента остался после остановки"
    assert not watchers_alive(), "наблюдатель настроек жив после выхода процесса"


async def test_the_first_runs_of_the_start_ticks_come_after_every_start_step(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    stop, task = await _up(conf_of(tmp_path, sockdir, "server", bot_uid=os.getuid() + 1), journal)
    try:
        await until(lambda: all(journal.has("job", name) for name in SERVER_AT_START), "первый ход тактов at_start")
    finally:
        stop.set()
        await asyncio.wait_for(task, 3 * main.TASK_STOP_S)
    steps = [i for i, (what, _) in enumerate(journal.lines) if what == "step"]
    for name in SERVER_AT_START:
        first = journal.index("job", name)
        assert first > max(steps), f"такт {name} пошёл раньше шага старта: {journal.lines}"
    assert journal.index("job", "routing.sync") > journal.index("step", "routing.cold_start")
    assert journal.index("job", "slots.smb") > journal.index("step", "resolver.offer")
    # резолвер администратора — за дополнением юнита и до первого такта записей сервисов, как в выпуске 4.2
    assert journal.index("step", "resolver.offer") < journal.index("step", "resolver.admin") \
        < journal.index("job", "slots.smb")


async def test_the_fresh_install_mark_is_taken_after_the_start_steps(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)
    conf = conf_of(tmp_path, sockdir, "gateway", bot_uid=os.getuid() + 1)
    (conf.data / main.FRESH).write_text("")
    seen: list[bool] = []
    real = journal._step

    def step(name, fn):
        if name != "gw.join.first_start":
            return real(name, fn)

        def first_start():
            seen.append((conf.data / main.FRESH).exists())
            fn()
        return real(name, first_start)
    monkeypatch.setattr(journal, "_step", step)
    stop, task = await _up(conf, journal)
    stop.set()
    await asyncio.wait_for(task, 3 * main.TASK_STOP_S)
    assert seen == [True], "шаг первого старта не увидел метку установки"
    assert not (conf.data / main.FRESH).exists(), "метка установки осталась после шагов старта"


# ── ожидание службы хоста ────────────────────────────────────────────────────

def _refusing(monkeypatch, outcomes):
    """`_greet` отказывает по списку (`None` — принял привет); паузы — записью без сна."""
    calls = iter(outcomes)
    pauses: list[float] = []

    def greet(path):
        why = next(calls)
        if why is not None:
            raise RemoteError("unavailable" if why == "connect" else "version", {"why": why}, via="core")
    monkeypatch.setattr(main, "_greet", greet)

    async def pause(stop, seconds):
        pauses.append(seconds)
        return False
    monkeypatch.setattr(main, "_pause", pause)
    return pauses


async def test_the_host_service_is_awaited_with_a_growing_pause_and_one_line_per_kind(monkeypatch, caplog):
    pauses = _refusing(monkeypatch, ["connect"] * 5 + ["old"] * 2 + [None])
    assert await main._reach("/x/core.sock", asyncio.Event())
    first, last = timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST
    assert pauses[0] == first and pauses[-1] == last and pauses == sorted(pauses) and max(pauses) == last
    assert pauses == [min(first * 2 ** i, last) for i in range(len(pauses))]
    told = [r for r in caplog.records if r.name == main.log.name and r.levelname == "WARNING"]
    assert len(told) == 2, "строка журнала — раз на вид отказа"


async def test_a_signal_while_waiting_for_the_host_service_ends_with_no_socket(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=os.getuid() + 1)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def greet(path):
        loop.call_soon_threadsafe(stop.set)
        raise RemoteError("unavailable", {"why": "connect"}, via="core")
    monkeypatch.setattr(main, "_greet", greet)
    await asyncio.wait_for(main.serve(conf, stop), main.TASK_STOP_S)
    assert not os.path.lexists(conf.sock)
    assert journal.stops() == ["Kernel.close"]


# ── отказы старта ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("refusal", [lambda: RuntimeError("DUMMY"), WriteBusy], ids=["error", "write_busy"])
async def test_a_fatal_start_step_stops_the_start_before_the_socket(tmp_path, sockdir, monkeypatch, refusal):
    """Отказ шага с `fatal` — отказ старта, и его слово доходит до строки отказа: «база занята» не теряется."""
    journal = Journal(monkeypatch)
    host_reached(monkeypatch, journal)

    def boom(*args):
        raise refusal()
    monkeypatch.setattr(users_starts, "service_profile", boom)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=os.getuid() + 1)
    with pytest.raises(main.NotUp) as got:
        await main.serve(conf, asyncio.Event())
    assert str(refusal()) in str(got.value)
    assert not journal.has("listener", "start") and not os.path.lexists(conf.sock)
    assert journal.stops() == ["HostClient.close", "Kernel.close"]


async def test_a_database_of_the_former_line_is_refused_and_left_as_it_was(tmp_path, sockdir, monkeypatch):
    journal = Journal(monkeypatch)
    conf = conf_of(tmp_path, sockdir, "server", bot_uid=os.getuid() + 1)
    path = conf.data / main.DB_FILE
    con = sqlite3.connect(path)
    con.execute(f"CREATE TABLE {migrate.ANCHOR_TABLE} (id INTEGER)")
    con.execute(f"INSERT INTO {migrate.ANCHOR_TABLE} VALUES (7)")
    con.commit()
    con.close()
    with pytest.raises(main.NotUp):
        await main.serve(conf, asyncio.Event())
    con = sqlite3.connect(path)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master")]
        rows = con.execute(f"SELECT id FROM {migrate.ANCHOR_TABLE}").fetchall()
        version = con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()
    assert (names, rows, version) == ([migrate.ANCHOR_TABLE], [(7,)], 0), "база прежней линии тронута"
    assert not os.path.lexists(conf.sock)


def test_a_start_that_failed_is_code_1_in_one_line(monkeypatch, capsys):
    exit_held(monkeypatch)
    monkeypatch.setenv("AWG_AGENT_ROLE", "server")
    monkeypatch.setenv("AWG_AGENT_BOT_UID", str(os.geteuid() + 1))

    async def refused(conf, stop, **kw):
        raise main.NotUp("DUMMY")
    monkeypatch.setattr(main, "serve", refused)
    assert main.main() == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("[awg-agent] ") and "DUMMY" in err[0]

