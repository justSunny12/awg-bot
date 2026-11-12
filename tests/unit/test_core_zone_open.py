"""core: процесс открытия резерва и сертификат вебхука гостя (`core/zone/opener.py`,
операции `zone.open_start`, `open_send`, `open_state`, `open_stop`, `webhook_cert`).

Хост — подставной (`FakeHost`), юнит процесса открытия — `OpenUnit` из corekit:
видно, какую команду core отдал `systemd-run`, какие файлы и с какими правами он
положил, как читает свойства юнита.

Цена ошибки:
- вход процесса (доли кворума, аварийный код, ключ пакета, токен провайдера
  DNS) в аргументах, журнале или на постоянном диске — секреты второй стороны
  видны всем на чужом сервере; файл не 0600 — то же для локальных процессов;
- песочница беднее прежней — процесс открытия, разбирающий данные второй
  стороны, видит базу резерва, его env или пишет куда угодно; путь записи без
  «-», которого нет, — юнит падает кодом 226 до первой строки;
- потолок памяти не по прежней формуле — OOM посреди открытия или память
  хоста без предела;
- код завершения не так, как его отдавал `systemd-run --pipe`, — такт приёма
  иначе решает «без итога» и ждёт 35 минут;
- вторая строка процессу, который её не ждёт, или после его смерти — конверт с
  ключом пакета лежит без хозяина;
- `openssl` с именем хоста не по форме — чужие аргументы в команде от root;
- процессу открытия открыто запускать себя — код второй стороны правит хост.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from awgbot.common import callers
from awgbot.common.rsvsize import open_memory_mb
from awgbot.core.os.host import Done, LinuxHost
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT, PROGRAMS
from awgbot.core.zone import api as zone_api
from awgbot.core.zone import ops as Z
from awgbot.core.zone import opener as O
from awgbot.core.zone.model import OpenState
from awgbot.core.zone.ops import Zone
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.common import timeouts
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SCRIPTS, FakeHost, File, OpenUnit, core_over

pytestmark = pytest.mark.unit

ERR = f"{Z.STATE_DIR}/{O.ERR_NAME}"
DATA = '{"await_k": true, "self_host": "203.0.113.20"}'
SECRET = '{"k": "' + "ab" * 32 + '", "dns": {"token": "DUMMY-token"}}'
MB = 1024 * 1024


class _Env:
    """Модуль зоны над подставным хостом с установщиком на месте и юнитом процесса открытия."""

    def __init__(self, *, scripts=SCRIPTS, installer=True):
        self.host = FakeHost(scripts=(SCRIPTS,), helpers=(AWG_BOT,))
        if installer:
            self.host.files[AWG_BOT] = File(b"", 0o755)
        self.unit = OpenUnit(self.host)
        self.zone = Zone(self.host, Jobs(), scripts=scripts, links_dir="/var/lib/awg-test/links",
                         state=Path("/var/lib/awg-core"))

    def runs(self):
        return [e for e in self.host.events if e.kind == "run"]

    def refusal(self, call, *a):
        with pytest.raises(ApiError) as ei:
            call(*a)
        return ei.value

    def start(self, data=DATA, await_k=True, pkg=0, db=0, rep=0):
        self.zone.open_start(data, await_k, pkg, db, rep)
        return self.unit.launches[-1]


@pytest.fixture()
def env():
    return _Env()


# ── запуск: команда, песочница, окружение ───────────────────────────────────

# прежний перечень свойств песочницы (до службы хоста его собирал агент) — с теми же путями
def _former(memory_mb, *, base="/opt/awg-bot", data="/var/lib/awg-bot", env="/etc/awg-bot/env"):
    return ["-p", f"MemoryMax={memory_mb}M", "-p", "MemorySwapMax=0", "-p", "LimitCORE=0", "-p", "Nice=5",
            "-p", "PrivateTmp=yes", "-p", "ProtectHome=yes", "-p", "ProtectSystem=strict",
            "-p", "NoNewPrivileges=yes", "-p", "ProtectControlGroups=yes",
            "-p", f"InaccessiblePaths=-{env}",
            "-p", f"WorkingDirectory={base}",
            "-p", f"ReadWritePaths=-{Z.RUN_DIR} -{Z.VAR_DIR} -{Z.STATE_DIR}",
            "-p", f"TemporaryFileSystem={data}:ro",
            "-p", f"BindReadOnlyPaths=-{data}/reserve/guest.pkg -{data}/reserve/jrn"]


def test_the_sandbox_is_the_former_one_plus_the_input_directory(env):
    """Состав свойств — прежний, путь к путю; добавлены каталог входа в
    ReadWritePaths (процесс удаляет прочитанный вход), тоже с «-», и закрытия
    сверх файловых: привилегии, пространства имён, ядро, systemd хоста."""
    launch = env.start()
    argv = list(launch.argv)
    at = argv.index("-p")
    want = _former(192)
    rw = want.index(f"ReadWritePaths=-{Z.RUN_DIR} -{Z.VAR_DIR} -{Z.STATE_DIR}")
    want[rw] += f" -{O.OPEN_DIR}"
    hidden = want.index("InaccessiblePaths=-/etc/awg-bot/env")
    want[hidden] += " " + " ".join(O.NO_SYSTEMD)
    want[hidden - 1:hidden - 1] = ["-p", "CapabilityBoundingSet=CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH",
                                   "-p", "RestrictNamespaces=yes", "-p", "ProtectKernelTunables=yes",
                                   "-p", "ProtectKernelModules=yes"]
    props = argv[at:at + len(want)]
    assert props == want, props
    assert O.sandbox_props(base="/opt/awg-bot", data_dir="/var/lib/awg-bot", env_file="/etc/awg-bot/env",
                           run_dir=Z.RUN_DIR, var_dir=Z.VAR_DIR, state_dir=Z.STATE_DIR, open_dir=O.OPEN_DIR,
                           memory_mb=192) == want


def test_the_unit_is_the_installer_command_with_its_own_flags_and_environment(env):
    launch = env.start(await_k=False)
    argv = launch.argv
    assert argv[0] == "systemd-run" and argv[1:4] == ("--quiet", "--remain-after-exit", f"--unit={O.OPEN_UNIT}")
    assert "--pipe" not in argv and "--collect" not in argv, "без трубы и без уборки: код читается свойствами юнита"
    assert launch.args() == ("reserve", "open", "--input", launch.input), launch.args()
    env_of = dict(a[len("--setenv="):].split("=", 1) for a in argv if a.startswith("--setenv="))
    assert env_of == {"AWG_BOT_CONF_DIR": "/etc/awg-bot/conf", "AWG_BOT_DATA_DIR": "/var/lib/awg-bot",
                      "AWG_BOT_ENV": "/dev/null"}
    props = launch.props()
    assert props["StandardOutput"] == ["null"] and props["StandardError"] == [f"append:{ERR}"]
    assert O.OPEN_UNIT == callers.OPEN_UNITS[0], "служба хоста не узнает процесс по юниту — класса `open` нет"


def test_a_launch_that_waits_for_the_second_line_names_its_file(env):
    launch = env.start(await_k=True)
    assert launch.args()[-2:] == ("--line", launch.line) and launch.line.startswith(O.OPEN_DIR + "/")
    assert launch.line != launch.input


@pytest.mark.parametrize("pkg, db, rep", [(0, 0, 0), (100 * MB, 0, 0), (2 * MB, 40 * MB, 0), (1 * MB, 90 * MB, 30 * MB),
                                          (5 * MB + 1, 7 * MB - 3, 1)])
def test_the_memory_ceiling_is_the_former_formula_of_the_three_sizes(env, pkg, db, rep):
    launch = env.start(pkg=pkg, db=db, rep=rep)
    assert launch.props()["MemoryMax"] == [f"{open_memory_mb(pkg, db, rep)}M"]
    assert open_memory_mb(0) == 192 and open_memory_mb(100 * MB) == 528


def test_the_input_is_a_private_file_in_memory_and_never_an_argument(env, caplog):
    caplog.set_level("DEBUG")
    launch = env.start(data=SECRET, await_k=False)
    f = env.host.files[launch.input]
    assert f.data == SECRET.encode() and f.mode == 0o600
    assert launch.input.startswith(O.OPEN_DIR + "/") and O.OPEN_DIR.startswith("/run/")
    assert ("ab" * 32) not in " ".join(launch.argv) and "DUMMY-token" not in " ".join(launch.argv)
    assert "ab" * 32 not in caplog.text and "DUMMY-token" not in caplog.text
    folder = [e for e in env.host.events if e.kind == "mkdir" and e.path == O.OPEN_DIR]
    assert folder and folder[0].mode == 0o700
    second = env.start(data=SECRET, await_k=False)
    assert second.input != launch.input, "имя входа одно на все запуски — угадывается"
    assert launch.input not in env.host.files, "вход прошлого запуска, не прочитанный процессом, остался"


def test_the_zone_directories_exist_before_the_unit_and_are_private(env):
    env.start()
    kinds = [(e.kind, e.path or (e.argv[0] if e.argv else "")) for e in env.host.events]
    launch_at = next(i for i, e in enumerate(env.host.events) if e.kind == "run" and e.argv[0] == "systemd-run")
    made = {e.path: (i, e.mode) for i, e in enumerate(env.host.events) if e.kind == "mkdir"}
    for d in (Z.VAR_DIR, Z.STATE_DIR):
        assert d in made and made[d][0] < launch_at and made[d][1] == 0o700, (d, kinds)
    parent = str(Path(Z.STATE_DIR).parent)
    assert made[parent][1] == 0o755, "промежуточный каталог — как у os.makedirs"


def test_a_directory_that_cannot_be_made_refuses_and_launches_nothing(env):
    env.host.files[str(Path(Z.STATE_DIR).parent)] = File(b"DUMMY", 0o644)     # на месте каталога — файл
    e = env.refusal(env.zone.open_start, DATA, True, 0, 0, 0)
    assert (e.name, e.data.get("why"), e.data.get("path")) == ("failed", "dir", Z.STATE_DIR), e
    assert env.unit.launches == []


def test_the_stderr_file_starts_empty_and_private_on_every_launch(env):
    env.host.files[ERR] = File(b"old failure of the previous opening\n", 0o644)
    env.start()
    assert env.host.files[ERR].data == b"" and env.host.files[ERR].mode == 0o600
    writes = [i for i, e in enumerate(env.host.events) if e.kind == "write" and e.path == ERR]
    launch_at = next(i for i, e in enumerate(env.host.events) if e.kind == "run" and e.argv[0] == "systemd-run")
    assert writes and writes[0] < launch_at


def test_a_unit_that_is_not_set_up_is_failed_with_the_tail_and_the_input_is_gone(env):
    env.unit.fail = Done(1, "", "Failed to start transient service unit: Unit awg-bot-rsvopen.service already exists.")
    e = env.refusal(env.zone.open_start, SECRET, False, 0, 0, 0)
    assert e.name == "failed" and e.data.get("cmd") == "systemd-run" and "already exists" in e.data.get("tail", "")
    assert not [p for p in env.host.files if p.startswith(O.OPEN_DIR + "/")], "секреты остались после отказа запуска"
    assert env.refusal(env.zone.open_send, '{"sealed": "ab"}').data.get("why") == "not_waiting"


def test_without_systemd_run_there_is_no_unsandboxed_fallback(env):
    env.unit.fail = ApiError("unavailable", {"cmd": "systemd-run"})
    e = env.refusal(env.zone.open_start, DATA, True, 0, 0, 0)
    assert (e.name, e.data.get("cmd"), e.data.get("why")) == ("failed", "systemd-run", "absent"), e


def test_without_the_installer_or_the_scripts_nothing_is_launched():
    env = _Env(installer=False)
    e = env.refusal(env.zone.open_start, DATA, True, 0, 0, 0)
    assert (e.name, e.data.get("why")) == ("failed", "absent") and env.runs() == []
    env = _Env(scripts=None)
    assert env.refusal(env.zone.open_start, DATA, True, 0, 0, 0).name == "unavailable"


def test_a_running_previous_unit_is_stopped_before_the_launch(env):
    env.start()
    env.unit.rc = None
    env.start()
    cmds = [r.argv[:2] for r in env.runs() if r.argv[0] == "systemctl"]
    assert ("systemctl", "stop") in cmds and env.unit.stops == 1


@pytest.mark.parametrize("rc, stops", [(1, 0), (0, 1)], ids=["failed", "exited-zero"])
def test_a_finished_previous_unit_is_reset_before_the_launch(env, rc, stops):
    """Завершившийся юнит остаётся в systemd: упавший сбрасывается (`reset-failed`),
    успешный (`--remain-after-exit` — «активен») ещё и останавливается."""
    env.start()
    env.unit.rc = rc
    env.start()
    assert ("systemctl", "reset-failed", O.OPEN_SERVICE) in [r.argv for r in env.runs()]
    assert env.unit.stops == stops


# ── вторая строка ────────────────────────────────────────────────────────────

def test_the_second_line_lands_once_next_to_the_input_privately(env):
    launch = env.start(await_k=True)
    env.zone.open_send('{"sealed": "abab"}')
    f = env.host.files[launch.line]
    assert f.data == b'{"sealed": "abab"}' and f.mode == 0o600
    assert env.refusal(env.zone.open_send, '{"sealed": "cdcd"}').data.get("why") == "not_waiting"
    assert env.host.files[launch.line].data == b'{"sealed": "abab"}'


def test_the_second_line_is_refused_when_nobody_waits_for_it(env):
    assert env.refusal(env.zone.open_send, '{"sealed": "ab"}').data.get("why") == "not_waiting", "запуска не было"
    env.start(await_k=False)
    e = env.refusal(env.zone.open_send, '{"sealed": "ab"}')
    assert (e.name, e.data.get("why")) == ("denied", "not_waiting")
    assert not [p for p in env.host.files if p.endswith(".line")]


@pytest.mark.parametrize("how", ["exited", "killed"])
def test_the_second_line_to_a_process_that_is_gone_is_refused(env, how):
    launch = env.start(await_k=True)
    if how == "exited":
        env.unit.rc = 1
    else:
        env.unit.gone = True
    e = env.refusal(env.zone.open_send, '{"sealed": "ab"}')
    assert (e.name, e.data.get("why")) == ("denied", "not_running")
    assert launch.line not in env.host.files


def test_after_a_stop_the_second_line_is_refused(env):
    env.start(await_k=True)
    env.zone.open_stop()
    assert env.refusal(env.zone.open_send, '{"sealed": "ab"}').data.get("why") == "not_waiting"


# ── состояние и остановка ────────────────────────────────────────────────────

def test_the_state_says_none_running_and_exited(env):
    assert env.zone.open_state() == OpenState("none", None, "", "")
    env.start()
    assert env.zone.open_state().run == "running" and env.zone.open_state().code is None
    env.unit.rc = 226
    got = env.zone.open_state()
    assert (got.run, got.code, got.result) == ("exited", 226, "exit-code")
    env.unit.rc = 0
    assert (env.zone.open_state().run, env.zone.open_state().code) == ("exited", 0)
    shows = [r for r in env.runs() if r.argv[:2] == ("systemctl", "show")]
    assert shows and all(r.timeout <= timeouts.LOCAL_READ for r in shows)


@pytest.mark.parametrize("result, status, code", [("success", 0, 0), ("exit-code", 3, 3), ("exit-code", 137, 137),
                                                  ("signal", 9, 255), ("oom-kill", 9, 1), ("timeout", 0, 1),
                                                  ("exit-code", 0, 1), ("core-dump", 6, 1)])
def test_the_exit_code_is_what_systemd_run_used_to_give(result, status, code):
    assert O.exit_code(result, status) == code


def test_the_state_of_a_dead_process_carries_the_tail_of_its_stderr(env):
    env.start()
    env.host.files[ERR] = File("первая\nвторая\n\nтретья\n".encode() + b"x" * 400 + b"\n", 0o600)
    env.unit.rc = 1
    tail = env.zone.open_state().tail
    assert tail.startswith("третья · x") and len(tail) == 200 and "вторая" not in tail
    env.host.files.pop(ERR)
    assert env.zone.open_state().tail == "", "файла нет — хвоста нет, а не отказ"


def test_a_state_systemd_does_not_answer_is_a_refusal_not_a_fact(env):
    env.host.on(("systemctl", "show", O.OPEN_SERVICE), ApiError("failed", {"cmd": "systemctl", "why": "timeout"}))
    assert env.refusal(env.zone.open_state).name == "failed"
    env.host.on(("systemctl", "show", O.OPEN_SERVICE), Done(1, "", "Failed to connect to bus"))
    assert env.refusal(env.zone.open_state).name == "failed"


def test_the_stop_keeps_the_former_ceiling_and_sweeps_unread_input(env):
    launch = env.start(data=SECRET)
    env.zone.open_stop()
    stop = [r for r in env.runs() if r.argv == ("systemctl", "stop", O.OPEN_SERVICE)]
    assert stop and stop[-1].timeout == 30.0
    assert launch.input not in env.host.files
    env.host.on(("systemctl", "stop", O.OPEN_SERVICE), Done(5, "", "Unit awg-bot-rsvopen.service not loaded."))
    env.zone.open_stop()                                  # юнита нет — не отказ


# ── сертификат вебхука ───────────────────────────────────────────────────────

def _openssl(host, *, code=0, err=""):
    seen = []

    def answer(argv, stdin):
        seen.append(argv)
        if code == 0:
            host.files[argv[argv.index("-keyout") + 1]] = File(b"DUMMY-KEY", 0o644)
            host.files[argv[argv.index("-out") + 1]] = File(b"DUMMY-CERT", 0o644)
        return Done(code, "", err)
    host.on(("openssl",), answer)
    return seen


@pytest.mark.parametrize("name, san", [("203.0.113.20", "IP:203.0.113.20"), ("reserve.example.org", "DNS:reserve.example.org"),
                                       ("2001:db8::1", "IP:2001:db8::1"), ("awg-bot", "DNS:awg-bot")])
def test_the_certificate_is_made_with_the_former_arguments(env, name, san):
    seen = _openssl(env.host)
    got = env.zone.webhook_cert(name)
    (argv,) = seen
    key_tmp, crt_tmp = argv[argv.index("-keyout") + 1], argv[argv.index("-out") + 1]
    assert list(argv) == ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                          "-nodes", "-keyout", key_tmp, "-out", crt_tmp, "-days", "3650", "-subj", f"/CN={name}",
                          "-addext", f"subjectAltName={san}"]
    assert key_tmp.startswith(O.OPEN_DIR + "/") and crt_tmp.startswith(O.OPEN_DIR + "/"), "временные — в памяти core"
    assert (got.key, got.cert) == (f"{Z.RUN_DIR}/webhook.key", f"{Z.RUN_DIR}/webhook.crt")
    assert env.host.files[got.key].data == b"DUMMY-KEY" and env.host.files[got.key].mode == 0o600
    assert env.host.files[got.cert].data == b"DUMMY-CERT" and env.host.files[got.cert].mode == 0o644
    assert key_tmp not in env.host.files and crt_tmp not in env.host.files
    assert next(r for r in env.runs() if r.argv[0] == "openssl").timeout == O.CERT_S == 60.0


@pytest.mark.parametrize("name", ["reserve.example.org/CN=x", "a b", "x,DNS:evil", "x" * 254, "host\n", "é.example.org"])
def test_a_host_name_out_of_shape_is_refused_before_openssl(env, name):
    seen = _openssl(env.host)
    e = env.refusal(env.zone.webhook_cert, name)
    assert (e.name, e.data.get("why")) == ("invalid", "shape") and seen == []


def test_a_failing_openssl_is_failed_with_its_tail_and_leaves_nothing(env):
    _openssl(env.host, code=1, err="unknown option -addext")
    e = env.refusal(env.zone.webhook_cert, "203.0.113.20")
    assert e.name == "failed" and "unknown option -addext" in e.data.get("tail", "")
    assert not [p for p in env.host.files if p.startswith(O.OPEN_DIR + "/") or p.endswith("webhook.key")]


def _openssl_can_san() -> bool:
    if not shutil.which("openssl"):
        return False
    r = subprocess.run(["openssl", "req", "-help"], capture_output=True, text=True)
    return "-addext" in (r.stdout + r.stderr)


@pytest.mark.skipif(not _openssl_can_san(), reason="openssl с -addext нужен для проверки SAN")
@pytest.mark.parametrize("name, san", [("203.0.113.20", "IP Address:203.0.113.20"),
                                       ("reserve.example.org", "DNS:reserve.example.org")])
def test_the_real_certificate_names_the_reserve_in_san_and_the_key_is_private(tmp_path, name, san):
    run, mem = tmp_path / "run", tmp_path / "open"
    run.mkdir()
    opener = O.Opener(LinuxHost(), scripts=None, awg_bot=AWG_BOT, open_dir=str(mem), run_dir=str(run),
                      var_dir=str(tmp_path / "var"), state_dir=str(tmp_path / "state"),
                      ids=lambda: (os.getuid(), os.getgid()))
    got = opener.webhook_cert(name)
    text = subprocess.run(["openssl", "x509", "-in", got.cert, "-noout", "-text"], capture_output=True, text=True).stdout
    assert san in text, text
    assert stat.S_IMODE(os.stat(got.key).st_mode) == 0o600
    assert os.listdir(mem) == [], "временные файлы сертификата остались"


# ── договор и классы ─────────────────────────────────────────────────────────

def test_the_operations_and_their_kinds():
    ops = ops_of(zone_api.Api, "zone")
    assert kind_of(ops["open_state"]) == "read"
    for n in ("open_start", "open_send", "open_stop", "webhook_cert"):
        assert kind_of(ops[n]) == "act", n
    assert time_ms(ops["webhook_cert"]) == timeouts.CLASS_MS["script"] and O.CERT_S * 1000 < timeouts.CLASS_MS["script"]
    # самый долгий запуск: свойства не прочитаны — остановка и сброс вслепую, затем постановка юнита
    assert time_ms(ops["open_start"]) == timeouts.CLASS_MS["apply"] and O.STOP_S * 1000 < timeouts.CLASS_MS["apply"]
    assert O.SHOW_S + O.PREP_STOP_S + O.RESET_S + O.SPAWN_S < timeouts.LOCAL_APPLY


def test_openssl_is_on_the_list_of_programs():
    assert "openssl" in PROGRAMS


def _link(tmp_path, host, client):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


NEW = ("zone.open_start", "zone.open_send", "zone.open_state", "zone.open_stop", "zone.webhook_cert")


@pytest.mark.parametrize("client, want", [("agent", set(NEW)), ("open", {"zone.webhook_cert"}), ("cli", set()),
                                          ("guest", set())])
def test_only_the_agent_runs_the_opening_process_and_the_process_gets_only_its_certificate(tmp_path, client, want):
    ip = _link(tmp_path, FakeHost(scripts=(SCRIPTS,)), client)
    seen = set()
    for op in NEW:
        try:
            ip.call(op, {})
            seen.add(op)
        except RemoteError as e:
            if e.name != "unknown_op":
                seen.add(op)
    assert seen == want, sorted(seen ^ want)


def test_the_agent_starts_reads_and_stops_the_process_over_the_wire(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,), helpers=(AWG_BOT,))
    host.files[AWG_BOT] = File(b"", 0o755)
    unit = OpenUnit(host)
    zone = remote(zone_api.Api, "zone", _link(tmp_path, host, "agent"))
    zone.open_start(SECRET, True, 2 * MB, 40 * MB, 0)
    (launch,) = unit.launches
    assert host.files[launch.input].data == SECRET.encode()
    zone.open_send('{"sealed": "ab"}')
    assert unit.line_of(launch) == b'{"sealed": "ab"}'
    unit.rc = 3
    assert zone.open_state() == OpenState("exited", 3, "exit-code", "")
    zone.open_stop()
    assert unit.stops == 1
    with pytest.raises(ValueError):
        zone.open_start("x" * (64 * 1024 + 1), False, 0, 0, 0)     # вход больше предела формы — до провода
