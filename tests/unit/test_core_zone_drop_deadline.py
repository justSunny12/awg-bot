"""Снятие и стирание зоны при идущем подъёме — в срок вызывающего; потолок памяти процесса
открытия — по памяти хоста.

- ожидание идущего подъёма и скрипт снятия (стирания) вместе не дольше срока скрипта:
  скрипту — остаток, не меньше пола снятия; подъём кончился позже — `busy`, скрипт не
  запущен; без подъёма — прежний срок скрипта;
- снятие, дождавшееся подъёма, кончается раньше, чем клиент перестаёт ждать ответа:
  второй скрипт зоны (стирание после отказа по сроку) не идёт вперемешку с первым;
- потолок памяти процесса открытия — не выше памяти хоста без запаса для его служб и не
  ниже пола процесса открытия; память хоста не прочитана — как посчитан.

Цена ошибки: агент получает «нет ответа в срок», зовёт стирание, и служба хоста запускает
его, пока снятие ещё идёт, — перемешанное снятие зоны; снимок прошлого гостя на диске
поднимает потолок процесса открытия за память хоста в 1–2 ГБ.
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from awgbot.common import timeouts
from awgbot.common.rsvsize import GUEST_HOST_KEEP_MB, OPEN_MEM_FLOOR_MB, open_memory_cap_mb, open_memory_mb
from awgbot.core.iface.model import Opt
from awgbot.core.os.host import Done
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.zone import opener as O
from awgbot.core.zone import ops as Z
from awgbot.core.zone.model import Clone, ClonePeer, ZoneNets
from awgbot.core.zone.ops import Zone
from awgbot.proto.errors import ApiError
from tests.corekit import SCRIPTS, FakeHost, File, OpenUnit

pytestmark = pytest.mark.unit

SCRIPT = SCRIPTS + "reserve-zone-setup.sh"
NETS = ZoneNets("169.254.77.0/30", "169.254.77.4/30", "169.254.77.8/30", "169.254.96.0/19", 100)   # type: ignore[arg-type]
KEY = "A" * 43 + "="


class _Clock:
    """Монотонные часы зоны: сколько снятие «ждало» подъёма, называет тест. Первый вызов —
    начало ожидания (`asked`), следующие — тот же момент плюс `waited`."""

    def __init__(self, waited: float = 0.0):
        self.waited, self.asked, self.calls = waited, threading.Event(), 0

    def __call__(self) -> float:
        self.calls += 1
        self.asked.set()
        return 1000.0 if self.calls == 1 else 1000.0 + self.waited


def _zone(clock=None):
    host = FakeHost(scripts=(SCRIPTS,), helpers=(AWG_BOT,))
    return host, Zone(host, Jobs(), scripts=SCRIPTS, links_dir="/var/lib/awg-test/links",
                      state=Path("/var/lib/awg-core"), ids=lambda: (1234, 4321), clock=clock or _Clock())


def _take(zone):
    clone = Clone("awg0", "10.8.1.1/24", 51820, KEY, 1376, (Opt("Jc", "4"),),   # type: ignore[arg-type]
                  (ClonePeer("C" * 43 + "=", None, "10.8.1.2"),))                # type: ignore[arg-type]
    return zone.take(NETS, clone, (), ("10.8.1.1",), (), (), None, None, None, 0, 0)


def _runs(host, mode):
    return [e for e in host.events if e.kind == "run" and e.argv[:2] == (SCRIPT, mode)]


def test_the_wait_and_the_script_fit_in_the_callers_deadline():
    assert Z.TAKE_WAIT_S + Z.DROP_MIN_S <= Z.SCRIPT_S < timeouts.LOCAL_SCRIPT
    assert Z.DROP_MIN_S >= 30, "пол снятия короче остановки гостя"


@pytest.mark.parametrize("mode", ["teardown", "wipe"])
def test_without_a_take_the_script_gets_its_full_term(mode):
    host, zone = _zone()
    host.on((SCRIPT,), Done(0, "ok", ""))
    assert getattr(zone, mode)(NETS).ok
    assert [e.timeout for e in _runs(host, f"--{mode}")] == [Z.SCRIPT_S]


def _waiting(mode, waited):
    """Подъём идёт; снятие ждёт его в нити; подъём кончается, «прождав» `waited` с."""
    clock = _Clock(waited)
    host, zone = _zone(clock)
    go = threading.Event()
    host.on((SCRIPT, "--take"), lambda argv, stdin: (go.wait(5), Done(0, "ok", ""))[1])
    host.on((SCRIPT, f"--{mode}"), Done(0, "ok", ""))
    started = _take(zone)
    out: list = []

    def drop():
        try:
            out.append(getattr(zone, mode)(NETS))
        except ApiError as e:
            out.append(e)
    t = threading.Thread(target=drop)
    t.start()
    try:
        assert clock.asked.wait(5), "снятие не ждёт подъёма"
    finally:
        go.set()
    t.join(5)
    assert zone._jobs.wait(started.job, 5).ok
    return host, out


@pytest.mark.parametrize("mode", ["teardown", "wipe"])
def test_after_waiting_for_a_take_the_script_gets_what_is_left(mode):
    host, out = _waiting(mode, 25.0)
    assert out and not isinstance(out[0], ApiError) and out[0].ok, out
    (run,) = _runs(host, f"--{mode}")
    assert run.timeout == pytest.approx(Z.SCRIPT_S - 25.0)


@pytest.mark.parametrize("mode", ["teardown", "wipe"])
def test_a_take_that_ends_too_late_leaves_the_zone_busy_and_runs_no_script(mode):
    host, out = _waiting(mode, Z.SCRIPT_S - Z.DROP_MIN_S + 1)
    assert out and isinstance(out[0], ApiError) and (out[0].name, out[0].data.get("why")) == ("busy", "job"), out
    assert _runs(host, f"--{mode}") == []


def test_two_zone_scripts_do_not_overlap_after_a_drop_that_waited():
    """Снятие дождалось подъёма и уложилось в срок клиента: стирание, которое агент зовёт
    следом, начинается после конца снятия, а не поверх него."""
    clock = _Clock(40.0)
    host, zone = _zone(clock)
    go, live, overlap = threading.Event(), [], []

    def script(name):
        def run(argv, stdin):
            if live:
                overlap.append((live[0], name))
            live.append(name)
            try:
                return Done(0, "ok", "")
            finally:
                live.remove(name)
        return run
    host.on((SCRIPT, "--take"), lambda argv, stdin: (go.wait(5), Done(0, "ok", ""))[1])
    host.on((SCRIPT, "--teardown"), script("teardown"))
    host.on((SCRIPT, "--wipe"), script("wipe"))
    started = _take(zone)
    got: list = []
    t = threading.Thread(target=lambda: got.append(zone.teardown(NETS)))
    t.start()
    try:
        assert clock.asked.wait(5)
    finally:
        go.set()
    t.join(5)
    assert zone._jobs.wait(started.job, 5).ok and got and got[0].ok
    (run,) = _runs(host, "--teardown")
    assert 40.0 + run.timeout <= Z.SCRIPT_S < timeouts.LOCAL_SCRIPT, "снятие дольше, чем клиент ждёт ответа"
    assert zone.wipe(NETS).ok and overlap == []


# ── потолок памяти процесса открытия ────────────────────────────────────────

def _meminfo(host, total_mb):
    host.files[Z.MEMINFO] = File(f"MemTotal:       {total_mb * 1024} kB\n".encode(), 0o444)


def _open_memory(host, zone, rep_bytes):
    host.files[AWG_BOT] = File(b"", 0o755)
    unit = OpenUnit(host)
    zone.open_start('{"a": 1}', False, 0, 0, rep_bytes)
    assert unit.launches
    props = [e.argv for e in host.events if e.kind == "run" and e.argv[0] == "systemd-run"][-1]
    return next(p for p in props if str(p).startswith("MemoryMax=")).split("=", 1)[1]


@pytest.mark.parametrize("total_mb, want", [
    (2048, 2048 - GUEST_HOST_KEEP_MB), (300, OPEN_MEM_FLOOR_MB), (65536, None), (None, None)],
    ids=["small-host", "floor", "roomy", "unknown"])
def test_the_opening_ceiling_is_held_under_the_host_memory(total_mb, want):
    host, zone = _zone()
    if total_mb is not None:
        _meminfo(host, total_mb)
    rep = 4 * 1024 * 1024 * 1024                          # снимок прошлого гостя на диске — 4 ГиБ
    full = open_memory_mb(0, 0, rep)
    assert _open_memory(host, zone, rep) == f"{full if want is None else want}M"


def test_the_opening_cap_arithmetic():
    assert open_memory_cap_mb(0, 1024) == 0 and open_memory_cap_mb(16000, 0) == 16000
    assert open_memory_cap_mb(16000, 1024) == 1024 - GUEST_HOST_KEEP_MB
    assert open_memory_cap_mb(16000, 256) == OPEN_MEM_FLOOR_MB
    assert open_memory_cap_mb(OPEN_MEM_FLOOR_MB, 1024) == OPEN_MEM_FLOOR_MB, "честный потолок урезан"
    assert O.OPEN_UNIT
