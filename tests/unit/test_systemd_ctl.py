"""infra/systemd: start / stop / reset_failed, restart / enable / disable /
daemon_reload и живость гостя резерва через is_active.

restart, enable, disable и daemon-reload отдают итог целиком (код и вывод):
вызывающие — перезапуск dnsmasq списков, включение nftables, перезапуск
агента командой подключения — показывают человеку хвост stderr и держат свои
прежние потолки (снятие интерфейса после переезда перешло к core:
tests/unit/test_core_iface_life.py; юнит обвязки
шлюза — перечитывание и реассерт — перешёл к core: tests/unit/test_core_unit.py; наличие юнита dnsmasq при
развёртывании РФ-доступа спрашивает тоже core: tests/unit/test_core_route_provision.py). Сторож: прямых `systemctl restart|enable|
disable|daemon-reload` вне infra/systemd больше нет (кроме перечисленных ниже).

Что стережём: каждый вызов systemctl — с потолком; start с ненулевым кодом —
SubprocessError «код N» (как у копий в резерве, которые ловят именно его), stop
и reset-failed — код возврата без исключения (юнита нет или он не в failed —
не отказ); нет systemctl или завис — исключение ОС/таймаута как есть, решает
вызывающий. Живость гостя (rsvzone.guest_unit_active) — у core: `is-active` с потолком
15 с, молчащий systemctl — «не жив», а не исключение. Включение службы
nftables при первой постановке таблицы файервола — у core, с коротким потолком.

Цена ошибки: start, принявший ненулевой код за успех, — резерв считает гостя
поднятым, а гость не отвечает; вызов без потолка — повисший на
D-Bus systemctl держит такт резерва без предела; исключение из
guest_unit_active — такт приёма падает вместо повторного пуска гостя;
потерянный stderr перезапуска — «не перезапустить dnsmasq» без причины.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from awgbot.core.os.host import Done
from awgbot.infra import systemd
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit


def _rec(monkeypatch, rc=0, exc=None):
    seen = []

    def fake(argv, **kw):
        seen.append((list(argv), kw.get("timeout")))
        if exc is not None:
            raise exc
        return subprocess.CompletedProcess(argv, rc, b"", b"")
    monkeypatch.setattr(subprocess, "run", fake)
    return seen


def test_stop_and_reset_failed_call_systemctl_with_a_ceiling(monkeypatch):
    seen = _rec(monkeypatch)
    assert systemd.stop("awg-guest.service") == 0
    assert systemd.reset_failed("awg-guest.service", timeout=5) == 0
    assert seen == [(["systemctl", "stop", "awg-guest.service"], 60),
                    (["systemctl", "reset-failed", "awg-guest.service"], 5)]


def test_a_failed_stop_is_a_code(monkeypatch):
    _rec(monkeypatch, rc=5)
    assert systemd.stop("x.service") == 5 and systemd.reset_failed("x.service") == 5


def test_there_is_no_start_helper():
    """Пуск юнитов машина резерва делает сама (тесты наблюдают его подменой в её модулях):
    помощник пуска без вызывающих — мёртвый код."""
    assert not hasattr(systemd, "start")


@pytest.mark.parametrize("exc", [FileNotFoundError(2, "systemctl"), subprocess.TimeoutExpired(["systemctl"], 60)])
def test_no_systemctl_or_a_hang_reaches_the_caller(monkeypatch, exc):
    _rec(monkeypatch, exc=exc)
    for call in (systemd.stop, systemd.reset_failed):
        with pytest.raises((OSError, subprocess.SubprocessError)):
            call("x.service")


@pytest.mark.parametrize("answer, want", [
    (lambda: Done(0, "", ""), True), (lambda: Done(3, "", ""), False),
    (lambda: ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""}), False),
    (lambda: ApiError("unavailable", {"cmd": "systemctl"}), False)],
    ids=["active", "inactive", "hang", "no-systemctl"])
def test_the_guest_unit_liveness(core_inproc, answer, want):
    """Живость юнита гостя спрашивает core (`zone.guest_active`: `is-active` с
    потолком класса «чтение», 4 с); молчащий или отсутствующий systemctl — «не
    жив», а не исключение в такт резерва."""
    from awgbot.infra import rsvzone
    core_inproc.host.on(("systemctl", "is-active"), answer())
    assert rsvzone.guest_unit_active() is want
    runs = [(e.argv, e.timeout) for e in core_inproc.host.events if e.kind == "run"]
    assert runs == [(("systemctl", "is-active", "--quiet", rsvzone.GUEST_UNIT), 4.0)], runs


# ── restart / enable / disable / daemon-reload ──────────────────────────────

def _host(monkeypatch, answers=None):
    """subprocess.run: запись (argv, timeout); answers — argv[:2] → (rc, stdout, stderr) или исключение."""
    seen = []
    answers = answers or {}

    def fake(argv, **kw):
        seen.append((list(argv), kw.get("timeout")))
        got = answers.get(tuple(argv[:2]), (0, b"", b""))
        if isinstance(got, BaseException):
            raise got
        rc, out, err = got
        return subprocess.CompletedProcess(argv, rc, out, err)
    monkeypatch.setattr(subprocess, "run", fake)
    return seen


def test_restart_enable_disable_and_reload_give_the_whole_outcome_with_a_ceiling(monkeypatch):
    seen = _host(monkeypatch, {("systemctl", "restart"): (1, b"", b"job failed")})
    proc = systemd.restart("dnsmasq", timeout=30)
    assert proc.returncode == 1 and proc.stderr == b"job failed", "отказ перезапуска — итог, не исключение"
    assert systemd.enable("nftables").returncode == 0 and systemd.disable("awg-quick@awg1").returncode == 0
    assert systemd.daemon_reload().returncode == 0
    assert seen == [(["systemctl", "restart", "dnsmasq"], 30), (["systemctl", "enable", "nftables"], 30),
                    (["systemctl", "disable", "awg-quick@awg1"], 30), (["systemctl", "daemon-reload"], 30)]
    for exc in (FileNotFoundError(2, "systemctl"), subprocess.TimeoutExpired(["systemctl"], 30)):
        _host(monkeypatch, {("systemctl", v): exc for v in ("restart", "enable", "disable", "daemon-reload")})
        for call in (lambda: systemd.restart("x"), lambda: systemd.enable("x"), lambda: systemd.disable("x"),
                     systemd.daemon_reload):
            with pytest.raises((OSError, subprocess.SubprocessError)):
                call()


def test_the_lists_dnsmasq_restart_keeps_its_ceiling_and_its_reason(monkeypatch, tmp_path):
    from awgbot.common import config
    from awgbot.infra.routing import RoutingError, feeds
    seen = _host(monkeypatch, {("systemctl", "restart"): (1, b"", b"Job for dnsmasq.service failed")})
    with pytest.raises(RoutingError, match="^Не перезапустить dnsmasq: Job for dnsmasq.service failed$"):
        feeds.write_dnsmasq_conf("nftset=/x.ru/4#inet#awg_route#vpn_all\n", str(tmp_path / "lists.conf"))
    assert (["systemctl", "restart", config.ROUTING_DNSMASQ_SERVICE], 30) in seen


def test_enabling_nftables_keeps_the_short_ceiling(tmp_path):
    """Таблицу файервола закрепляет core: при первой постановке — `systemctl
    enable nftables` со своим коротким потолком (как было у бота: 10 с);
    завис — строка журнала, а не отказ постановки."""
    from awgbot.core.desired import Desired
    from awgbot.core.fw.host.guard import Guard
    from awgbot.core.fw.model import HostSpec
    from awgbot.proto.errors import ApiError
    from tests.corekit import GUARD_ENABLE, FakeHost, File, GuardKernel
    host = FakeHost()
    kernel = GuardKernel(host)
    host.files["/etc/nftables.conf"] = File(b'include "/etc/nftables.d/*.nft"\n', 0o644)
    desired = Desired(tmp_path / "desired")
    desired.open()
    guard = Guard(host, desired, tmp_path, timers=False)
    kernel.enable_fail = ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""})
    assert guard.put(HostSpec(ssh_port=22)).changed, "завис systemctl — таблица всё равно принята"
    runs = [e for e in host.events if e.kind == "run" and e.argv == GUARD_ENABLE]
    assert len(runs) == 1
    assert runs[0].timeout <= 10, f"потолок включения nftables — {runs[0].timeout} с, а был 10 с"


def test_retiring_an_interface_downs_it_and_takes_it_off_autostart(core_inproc, caplog):
    """Снятие интерфейса после переезда — у службы хоста (`iface.retire`): оба
    шага с потолками; нет systemctl — строка журнала, а не исключение."""
    from awgbot.core.iface import life
    from awgbot.domain.migration.exits import MigrationExitsMixin
    awg = core_inproc.awg().put("awg1", "[Interface]\nAddress = 10.9.1.1/24\n")
    core_inproc.host.on(("systemctl", "disable"), ApiError("unavailable", {"cmd": "systemctl"}))
    with caplog.at_level("WARNING"):
        MigrationExitsMixin._retire_interface("awg1")
    runs = [(e.argv, e.timeout) for e in core_inproc.host.events if e.kind == "run"]
    # вниз — остановкой юнита; подставной systemd интерфейс не опускает, его снимает `awg-quick down`
    look = (("awg", "show", "awg1", "listen-port"), life.READ_S)
    assert runs == [look, (("systemctl", "stop", "awg-quick@awg1"), life.STOP_S), look,
                    (("awg-quick", "down", awg.path("awg1")), life.DOWN_S),
                    (("systemctl", "disable", "awg-quick@awg1"), life.DISABLE_S)]
    assert life.STOP_S <= 30 and life.DOWN_S <= 30 and life.DISABLE_S <= 30, "потолки не длиннее прежних 30 с"
    assert "promote: интерфейс awg1 не погашен" in caplog.text and "systemctl" in caplog.text


def test_the_join_command_restarts_the_agent_through_the_host_service(monkeypatch, tmp_path, core_inproc):
    """Перезапуск агента командой подключения — приказом службе хоста (сама
    команда `systemctl` не зовёт); служба хоста отказала — отказ команды."""
    from awgbot.core.os.host import Done
    import types
    from awgbot.domain.gateway import join
    from awgbot.infra import gwguard
    from awgbot.util import jointoken
    from tools import join as cli
    monkeypatch.setattr(join, "JOIN_FILE", str(tmp_path / "join.json"))
    monkeypatch.setattr(join, "STATUS_FILE", str(tmp_path / "join.status"))
    monkeypatch.setattr(jointoken, "decode", lambda text: types.SimpleNamespace(
        join_id="j1", slot=2, version="4.2.0", expires=4102444800, host="203.0.113.1", channel_port=8787,
        link_port=51820))
    monkeypatch.setattr(cli, "_link_conf", lambda t: "[Interface]\n")
    monkeypatch.setattr(gwguard, "join_link", lambda conf, port, script="": (True, ""))
    seen = _host(monkeypatch)
    core_inproc.host.on(("systemctl", "--no-block", "restart"), Done(1, "", "Failed to restart awg-bot.service"))
    assert cli.cmd_join("токен") == 1
    assert seen == [], "команда подключения запустила процесс сама"
    assert core_inproc.calls == ["unit.restart"]
    assert ("systemctl", "--no-block", "restart", "awg-bot.service") in core_inproc.host.commands()


# ── сторож: systemctl — одним способом ──────────────────────────────────────

# машина резерва (её такты наблюдают тесты через подмену subprocess модулей)
# и обвязка SSH — переводятся отдельно; перезапуск своей службы — приказом службе хоста
_CTL_ALLOWED = {"awgbot/infra/systemd.py", "awgbot/infra/s" + "shd.py"}
# core трогает хост только своим хостом (Host.run и перечень программ) и в infra не ходит:
# рестарт резолвера после смены списков доменов делает он сам. Исключение — ровно этот
# модуль и ровно `restart`; enable/disable/daemon-reload ему по-прежнему нельзя
# Второе — закрепление таблицы файервола хоста: ровно `enable` (службы nftables) в её модуле
# Третье — записи резолвера администратора: ровно `restart` его экземпляра в их модуле
# Четвёртое — модуль юнитов core: перезапуск юнитов реестра и `daemon-reload` после правки строк юнита обвязки
# Пятое — снятие интерфейса сервера после переезда: ровно `disable` (юнита `awg-quick@<интерфейс>`) в его модуле
_CTL_CORE = {"awgbot/core/iface/life.py": frozenset({"disable"}),
             "awgbot/core/route/lists.py": frozenset({"restart"}),
             "awgbot/core/dns/records.py": frozenset({"restart"}),
             "awgbot/core/fw/host/guard.py": frozenset({"enable"}),
             "awgbot/core/unit/ops.py": frozenset({"restart", "daemon-reload"}),
             # смена порта sshd: перечитка юнитов и перезапуск sshd или его сокета — её же шаги и откат
             "awgbot/core/host/sshd.py": frozenset({"restart", "daemon-reload"})}


def test_no_module_runs_systemctl_restart_enable_disable_or_reload_itself():
    root = Path(__file__).resolve().parents[2]
    pat = re.compile(r'"systemctl",\s*"(restart|enable|disable|daemon-reload)"')
    bad = []
    for p in sorted([*(root / "awgbot").rglob("*.py"), *(root / "tools").rglob("*.py")]):
        rel = p.relative_to(root).as_posix()
        if rel in _CTL_ALLOWED or re.search(r"/reserve/(inbound|outbound)[^/]*\.py$|/reserve/openproc\.py$", rel):
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            m = pat.search(line)
            if m and m.group(1) in _CTL_CORE.get(rel, ()):
                continue
            if m:
                bad.append(f"{rel}:{n}: {line.strip()}")
    assert bad == [], "systemctl — через infra/systemd:\n" + "\n".join(bad)
