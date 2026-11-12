"""Служба хоста и каталоги гостя — границы привилегий зоны резерва.

- подъём зоны (`zone.take`) при работающем госте или при молчащем о нём systemd —
  отказ тем же правилом и кодом, что у нового хранилища перед процессом открытия:
  каталоги гостю раздаются последним шагом подъёма, и живой гость подменял бы
  звенья путей; ничего не тронуто;
- каталог, созданный службой хоста, получает права по своему дескриптору: подменённый
  ссылкой — отказ, а не права цели ссылки;
- новое открытие сначала останавливает прежний процесс открытия и убирает его вход,
  и только потом монтирует хранилище заново;
- юнит процесса открытия: systemd хоста закрыт тем же перечнем, что у юнитов гостя,
  привилегии — только чтение и запись чужих файлов, без своих пространств имён, без
  правки параметров и модулей ядра;
- файл гостю (`zone.guest_put`) процессу открытия — только отметка `tg_take`;
- потолок памяти гостя — не выше памяти хоста без запаса для его служб (и не ниже пола скрипта);
- снятие и стирание зоны при идущем подъёме ждут его итога;
- после перезапуска службы хоста вторая строка процессу открытия не теряется молча:
  отказ с причиной; каталог данных у восстановления — по тому же правилу, что у
  процесса открытия.

Цена ошибки: при живом госте раздача владельцев по ссылке отдаёт ему файл хоста или
закрывает чужой каталог; прежний процесс открытия дописывает файлы прежнего пакета
в новое хранилище; процесс открытия, взломанный данными второй стороны, запускает
юнит мимо песочницы; гость своим файлом снимает себе потолок памяти; снятие зоны
раньше конца подъёма — гость поднят на снятой зоне.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from awgbot.common.rsvsize import GUEST_HOST_KEEP_MB, GUEST_MEM_FLOOR_MB, guest_memory_cap_mb, meminfo_total_mb
from awgbot.core.iface.model import Opt
from awgbot.core.os.host import Done, LinuxHost
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update import ops as U
from awgbot.core.zone import api as zone_api
from awgbot.core.zone import opener as O
from awgbot.core.zone import ops as Z
from awgbot.core.zone.model import Clone, ClonePeer, ZoneNets
from awgbot.core.zone.ops import Zone
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Fd
from tests.archkit import ROOT
from tests.corekit import SCRIPTS, FakeHost, File, OpenUnit, core_over

pytestmark = pytest.mark.unit

SCRIPT = SCRIPTS + "reserve-zone-setup.sh"
NETS = ZoneNets("169.254.77.0/30", "169.254.77.4/30", "169.254.77.8/30", "169.254.96.0/19", 100)   # type: ignore[arg-type]
KEY = "A" * 43 + "="
GUEST_ASK = ("systemctl", "is-active", Z.GUEST_UNIT)


def _zone(host=None):
    host = host or FakeHost(scripts=(SCRIPTS,), helpers=(AWG_BOT,))
    return host, Zone(host, Jobs(), scripts=SCRIPTS, links_dir="/var/lib/awg-test/links",
                      state=Path("/var/lib/awg-core"), ids=lambda: (1234, 4321))


def _clone():
    return Clone("awg0", "10.8.1.1/24", 51820, KEY, 1376, (Opt("Jc", "4"),),   # type: ignore[arg-type]
                 (ClonePeer("C" * 43 + "=", None, "10.8.1.2"),))                # type: ignore[arg-type]


def _take(zone, memory_mb=0, extras=()):
    return zone.take(NETS, _clone(), extras, ("10.8.1.1",), (), (), None, None, None, memory_mb, 0)


# ── подъём зоны при работающем госте ────────────────────────────────────────

@pytest.mark.parametrize("answer", [Done(0, "active\n", ""), Done(0, "activating\n", ""), Done(0, "", ""),
                                    ApiError("failed", {"cmd": "systemctl"})],
                         ids=["active", "activating", "silent", "systemd-down"])
def test_take_while_the_guest_works_or_is_unknown_is_busy_and_touches_nothing(answer):
    host, zone = _zone()
    host.on(GUEST_ASK, answer)
    with pytest.raises(ApiError) as ei:
        _take(zone)
    assert (ei.value.name, ei.value.data.get("why")) == ("busy", "guest"), ei.value
    assert [e.kind for e in host.events] == ["run"] and host.commands() == [GUEST_ASK]
    assert zone._jobs.running() == () and zone._jobs._jobs == {}


@pytest.mark.parametrize("state", ["inactive", "failed"])
def test_take_with_the_guest_stopped_goes_as_before(state):
    host, zone = _zone()
    host.on(GUEST_ASK, Done(3, state + "\n", ""))
    host.on((SCRIPT,), Done(0, "take: ok", ""))
    assert zone._jobs.wait(_take(zone).job, 5).ok
    assert host.commands()[0] == GUEST_ASK and host.commands()[-1][:2] == (SCRIPT, "--take")


def test_take_and_a_fresh_store_refuse_by_the_same_rule_and_code():
    """Одно правило на обе точки: то же состояние systemd — тот же отказ."""
    host, zone = _zone()
    host.files[AWG_BOT] = File(b"", 0o755)
    unit = OpenUnit(host)
    unit.guest = "active"
    refusals = []
    for call in (lambda: _take(zone), lambda: zone.open_start('{"a": 1}', False, 0, 0, 0)):
        with pytest.raises(ApiError) as ei:
            call()
        refusals.append((ei.value.name, ei.value.data))
    assert refusals[0] == refusals[1] == ("busy", {"why": "guest"}), refusals


# ── каталог службы хоста: права по дескриптору ──────────────────────────────

def test_a_made_directory_gets_the_named_mode_whatever_the_umask(tmp_path):
    old = os.umask(0o077)
    try:
        LinuxHost().mkdir(str(tmp_path / "awg"), mode=0o750)
    finally:
        os.umask(old)
    assert os.lstat(tmp_path / "awg").st_mode & 0o777 == 0o750


def test_a_directory_swapped_for_a_link_right_after_making_is_refused(tmp_path, monkeypatch):
    victim = tmp_path / "victim"
    victim.mkdir()
    os.chmod(victim, 0o755)
    real = os.mkdir

    def swapped(path, mode=0o777, *a, **kw):
        if str(path).endswith("/awg"):
            os.symlink(victim, path)                       # гость успел подменить созданный каталог ссылкой
            return None
        return real(path, mode, *a, **kw)
    monkeypatch.setattr(os, "mkdir", swapped)
    with pytest.raises(OSError):
        LinuxHost().mkdir(str(tmp_path / "awg"), mode=0o700)
    monkeypatch.undo()
    assert os.lstat(victim).st_mode & 0o777 == 0o755, "права ушли цели ссылки"


# ── новое открытие: прежний процесс — до нового хранилища ───────────────────

def test_a_new_opening_stops_the_previous_process_before_the_store_is_mounted_anew():
    host, zone = _zone()
    host.files[AWG_BOT] = File(b"", 0o755)
    unit = OpenUnit(host)
    zone.open_start('{"a": 1}', True, 0, 0, 0)            # прежний процесс работает и не прочёл вход
    left = unit.launches[-1].input
    host.files[left] = File(b"{}", 0o600)
    host.events.clear()
    zone.open_start('{"a": 2}', False, 0, 0, 0)
    order = [(e.kind, e.argv[:3] if e.kind == "run" else e.path) for e in host.events]
    stop = order.index(("run", ("systemctl", "stop", f"{O.OPEN_UNIT}.service")))
    swept = order.index(("remove", left))
    fresh = next(i for i, (k, what) in enumerate(order) if k == "run" and what[:2] == (SCRIPT, "--store-fresh"))
    launch = next(i for i, (k, what) in enumerate(order) if k == "run" and what[0] == "systemd-run")
    assert order.index(("run", GUEST_ASK)) < stop < swept < fresh < launch, order


# ── песочница процесса открытия ─────────────────────────────────────────────

def _props():
    out = O.sandbox_props(base="/opt/awg-bot", data_dir="/var/lib/awg-bot", env_file="/etc/awg-bot/env",
                          run_dir=Z.RUN_DIR, var_dir=Z.VAR_DIR, state_dir=Z.STATE_DIR, open_dir=O.OPEN_DIR,
                          memory_mb=192)
    got: dict[str, list[str]] = {}
    for i in range(0, len(out), 2):
        assert out[i] == "-p"
        key, _, value = out[i + 1].partition("=")
        got.setdefault(key, []).append(value)
    return got


def test_the_opening_unit_is_shut_off_from_systemd_namespaces_and_the_kernel():
    props = _props()
    assert props["CapabilityBoundingSet"] == ["CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH"]
    for key in ("RestrictNamespaces", "ProtectKernelTunables", "ProtectKernelModules", "NoNewPrivileges"):
        assert props[key] == ["yes"], key
    (hidden,) = props["InaccessiblePaths"]
    assert set(O.NO_SYSTEMD) <= set(hidden.split()) and "-/etc/awg-bot/env" in hidden.split()
    assert "AmbientCapabilities" not in props


def test_the_closed_systemd_paths_are_one_list_for_the_opening_and_the_guest_units():
    text = (ROOT / "install" / "reserve-zone-setup.sh").read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("NO_SYSTEMD="))
    assert line == f'NO_SYSTEMD="{" ".join(O.NO_SYSTEMD)}"', line
    assert text.count("InaccessiblePaths=$NO_SYSTEMD") == 2, "юниты гостя и резолвера — не тем же перечнем"


# ── файл гостю: класс × имя ─────────────────────────────────────────────────

def _link(tmp_path, host, client):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


@pytest.mark.parametrize("client, name, allowed", [
    ("agent", "rep.bin", True), ("agent", "tg_pool.json", True), ("agent", "tg_take", True),
    ("open", "rep.bin", False), ("open", "tg_pool.json", False), ("open", "tg_take", True)])
def test_the_opening_process_may_put_only_the_webhook_mark(tmp_path, client, name, allowed):
    host = FakeHost(scripts=(SCRIPTS,))
    zone = remote(zone_api.Api, "zone", _link(tmp_path, host, client))
    folder = Z.GUEST_FILES[name][0]
    with tempfile.TemporaryFile() as f:
        f.write(b"1")
        f.flush()
        if allowed:
            zone.guest_put(name, Fd(f.fileno()))
            assert f"{folder}/{name}" in host.files
        else:
            with pytest.raises(RemoteError) as ei:
                zone.guest_put(name, Fd(f.fileno()))
            assert (ei.value.name, ei.value.data.get("why")) == ("denied", "class"), ei.value
            assert f"{folder}/{name}" not in host.files and not [e for e in host.events if e.kind == "place"]


# ── потолок памяти гостя и память хоста ─────────────────────────────────────

def _meminfo(host, total_mb):
    host.files[Z.MEMINFO] = File(f"MemTotal:       {total_mb * 1024} kB\nMemFree:  1 kB\n".encode(), 0o444)


@pytest.mark.parametrize("total_mb, want", [(8192, 3000), (3256, 3000), (2048, 2048 - GUEST_HOST_KEEP_MB),
                                            (512, GUEST_MEM_FLOOR_MB), (None, 3000)],
                         ids=["roomy", "fits", "host-less-keep", "floor", "unknown"])
def test_the_guest_ceiling_is_held_under_the_host_memory_less_its_own_keep(total_mb, want):
    host, zone = _zone()
    if total_mb is not None:
        _meminfo(host, total_mb)
    host.on((SCRIPT,), Done(0, "ok", ""))
    assert zone._jobs.wait(_take(zone, memory_mb=3000).job, 5).ok
    run = [e for e in host.events if e.kind == "run" and e.argv[:2] == (SCRIPT, "--take")][0]
    assert run.env["GUEST_MEMORY_MB"] == str(want)
    zone.guest_mem(NETS, 3000)
    run = [e for e in host.events if e.kind == "run" and e.argv[:2] == (SCRIPT, "--guest-mem")][0]
    assert run.env["GUEST_MEMORY_MB"] == str(want)


def test_the_cap_arithmetic():
    assert meminfo_total_mb("MemTotal:  2048000 kB\n") == 2000 and meminfo_total_mb("garbage") == 0
    assert guest_memory_cap_mb(0, 1024) == 0, "умолчание скрипта не подменяется числом"
    assert guest_memory_cap_mb(980, 0) == 980 and guest_memory_cap_mb(980, 4096) == 980
    # честный потолок малого хоста не урезается: 980 МБ на хосте в 1,25 ГБ остаётся 980
    assert guest_memory_cap_mb(980, 1280) == 980 and guest_memory_cap_mb(980, 1024) == 1024 - GUEST_HOST_KEEP_MB


# ── снятие при идущем подъёме ───────────────────────────────────────────────

class _Said(logging.Handler):
    def __init__(self, words):
        super().__init__()
        self.words, self.seen = words, threading.Event()

    def emit(self, record):
        if self.words in record.getMessage():
            self.seen.set()


@pytest.mark.parametrize("mode", ["teardown", "wipe"])
def test_teardown_and_wipe_wait_for_a_running_take(mode, caplog):
    caplog.set_level(logging.INFO, "awgbot.core")
    host, zone = _zone()
    go, order = threading.Event(), []
    host.on((SCRIPT, "--take"), lambda argv, stdin: (go.wait(5), order.append("take"), Done(0, "ok", ""))[2])
    host.on((SCRIPT, f"--{mode}"), lambda argv, stdin: (order.append(mode), Done(0, "ok", ""))[1])
    said = _Said("жду его итога")
    logging.getLogger("awgbot.core").addHandler(said)
    try:
        started = _take(zone)
        done = []
        t = threading.Thread(target=lambda: done.append(getattr(zone, mode)(NETS)))
        t.start()
        assert said.seen.wait(5), "снятие не ждёт подъёма"
        assert order == []
        go.set()
        t.join(5)
    finally:
        logging.getLogger("awgbot.core").removeHandler(said)
        go.set()
    assert zone._jobs.wait(started.job, 5).ok and done and done[0].ok
    assert order == ["take", mode], order


def test_teardown_without_a_take_does_not_wait(caplog):
    host, zone = _zone()
    host.on((SCRIPT,), Done(0, "ok", ""))
    caplog.set_level(logging.INFO, "awgbot.core")
    assert zone.teardown(NETS).ok and zone.wipe(NETS).ok
    assert "жду его итога" not in caplog.text


def test_a_failed_take_releases_the_zone_for_teardown():
    host, zone = _zone()
    host.on((SCRIPT, "--take"), Done(1, "", "ОШИБКА"))
    host.on((SCRIPT, "--teardown"), Done(0, "ok", ""))
    assert not zone._jobs.wait(_take(zone).job, 5).ok
    assert zone.teardown(NETS).ok and zone._jobs.wait(_take(zone).job, 5).done


# ── перезапуск службы хоста посреди открытия, каталог данных восстановления ──

def test_after_a_host_service_restart_the_second_line_is_refused_with_a_reason():
    """Служба хоста перезапустилась посреди открытия: новый каталог входа процесс в своей
    песочнице не видит, и куда класть строку, новая служба не знает — отказ с причиной
    (агент говорит её словами), а не строка в никуда до срока ожидания."""
    host, zone = _zone()
    host.files[AWG_BOT] = File(b"", 0o755)
    OpenUnit(host)
    zone.open_start('{"await_k": true}', True, 0, 0, 0)
    runtime = os.path.dirname(O.OPEN_DIR) + "/"           # каталог времени работы службы при её остановке — заново пустым
    for path in [p for p in host.files if p.startswith(runtime)]:
        del host.files[path]
    _host, after = _zone(host)                            # новый процесс службы хоста, юнит открытия жив
    with pytest.raises(ApiError) as ei:
        after.open_send('{"sealed": "ab"}')
    assert (ei.value.name, ei.value.data.get("why")) == ("denied", "not_waiting"), ei.value


def test_the_restore_data_directory_follows_the_same_rule_as_the_opening():
    code = ("import json; from awgbot.core.update import ops as U; from awgbot.core.zone import opener as O; "
            "print(json.dumps([U.DATA_DIR, O.APP_DATA_DIR]))")
    env = {k: v for k, v in os.environ.items() if k != "AWG_BOT_DATA_DIR"}
    for over, want in ((None, "/var/lib/awg-bot"), ("/var/lib/awg-lab-node", "/var/lib/awg-lab-node")):
        run_env = dict(env, **({"AWG_BOT_DATA_DIR": over} if over else {}))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=run_env, cwd=str(ROOT),
                             timeout=60)
        assert out.returncode == 0, out.stderr
        assert out.stdout.strip() == f'["{want}", "{want}"]', out.stdout
    assert U.DATA_DIR == O.APP_DATA_DIR
