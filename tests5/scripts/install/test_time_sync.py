"""Синхронизация времени хоста (install/lib/timesync.sh, `ensure_time_sync`): установка, перенастройка и
обновление включают службу времени, а чужое и непрочитанное не трогают.

Настоящая часть целиком под `set -euo pipefail`; `timedatectl`, `systemctl`, `systemd-detect-virt`, `dpkg-query`,
`apt-get` и `sleep` — подставные, с общим состоянием хоста; `timeout` — настоящий. В PATH только они: до служб
машины прогона часть не дотянется.

Цена ошибки: часы без службы времени уходят — TLS отказывает, рукопожатие AWG отвергается; служба, поставленная
поверх chrony, снесла бы его; правка под OMV пропала бы при его «Применить»; отказ или зависший вызов посреди
обновления оставил бы хост с остановленными частями.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import LIB_DIR, fake_cmd
from tests5.scripts.install import (test_gateway_first_run, test_parts_first_run, test_reconfigure_gw_join,
                                    test_reconfigure_no_token)
from tests5.scripts.update import test_parts_lifecycle

pytestmark = pytest.mark.unit

PART = (LIB_DIR / "timesync.sh").read_text(encoding="utf-8")
LOCK = "-o DPkg::Lock::Timeout=120"
CONF = ("-o Dpkg::Options::=--force-confdef", "-o Dpkg::Options::=--force-confold")
HANG = "exec /bin/sleep 600\n"
PENDING, UNREAD = "UDP 123", "README"                    # по чему видно строку: чего ждать и где читать


class _Host:
    """Хост: `sync`, `ntp`, `can` — что отвечает timedated; `virt` — слово systemd-detect-virt; `active` — работающие
    юниты иных программ времени; `packages` — «имя: состояние» в dpkg; `omv` — есть ли база OMV; `after` — на
    которой секунде после включения службы часы сверятся (0 — никогда)."""

    def __init__(self, tmp: Path, *, sync: str = "no", ntp: str = "no", can: str = "no", virt: str = "none",
                 active: tuple[str, ...] = (), packages: dict[str, str] | None = None, omv: bool = False,
                 after: int = 1) -> None:
        self.tmp, self.bin, self.state = tmp, tmp / "bin", tmp / "state"
        self.limit = 30                                  # потолки внешних вызовов, с: занятая машина не «зависла»
        self.bin.mkdir()
        self.state.mkdir()
        for name, value in (("NTPSynchronized", sync), ("NTP", ntp), ("CanNTP", can)):
            (self.state / name).write_text(f"{value}\n", encoding="utf-8")
        self.log = tmp / "calls.log"
        self.omv = tmp / "omv.xml"
        if omv:
            self.omv.write_text("<config/>\n", encoding="utf-8")
        for name in ("timeout", "env"):
            (self.bin / name).symlink_to(shutil.which(name) or f"/usr/bin/{name}")
        s = self.state
        # ответ — только спрошенные свойства, по строке; служба включается — NTP=yes
        self.fake("timedatectl", 'case "$1" in\n'
                  f' show) shift; while [ $# -gt 0 ]; do [ "$1" = -p ] || exit 1; read -r v < "{s}/$2"; echo "$2=$v"; shift 2; done ;;\n'
                  f' set-ntp) echo "$2" > "{s}/on"; echo yes > "{s}/NTP" ;;\n *) exit 1 ;;\nesac\n', quiet="show")
        self.fake("systemd-detect-virt", f'[ "$*" = -c ] || exit 1\necho "{virt}"\n[ "{virt}" != none ]\n', quiet="-c")
        words = " ".join(active)
        self.fake("systemctl", 'case "$1" in\n is-active) shift; rc=3; for u in "$@"; do\n'
                  f'  case " {words} " in *" $u "*) echo active; rc=0 ;; *) echo inactive ;; esac; done; exit $rc ;;\n'
                  f' enable) : > "{s}/on"; echo yes > "{s}/NTP" ;;\nesac\n', quiet="is-active")
        table = "".join(f'  {n}) echo "{st} {n}" ;;\n' for n, st in (packages or {}).items())
        self.fake("dpkg-query", 'rc=0; shift 3\nfor p in "$@"; do\n case "$p" in\n' + table + "  *) rc=1 ;;\n esac\ndone\n"
                  "exit $rc\n", quiet="-W")
        self.fake("apt-get", "exit 0\n")
        # секунды идут подставным sleep: на `after`-й после включения часы сверены
        self.fake("sleep", f'n=0; [ ! -f "{s}/slept" ] || read -r n < "{s}/slept"; n=$((n + 1)); echo $n > "{s}/slept"\n'
                  f'if [ -f "{s}/on" ] && [ "$n" -eq {after} ]; then echo yes > "{s}/NTPSynchronized"; fi\n', quiet="1", outside=False)

    def fake(self, name: str, body: str, *, quiet: str = "", outside: bool = True) -> None:
        """Подставная программа; вызовы — в журнал, кроме чтений (первое слово — `quiet`). Внешней (`outside`) замок
        установки и поток ввода не достаются — иначе в журнале LEAK. Зависшая (`HANG`) — потолки прогона короче."""
        self.limit = 3 if HANG in body else self.limit
        head = "" if not outside else (f'if [ -e /dev/fd/9 ] || read -r x; then echo "LEAK {name} $*" >> "{self.log}"; fi\n')
        head += (f'[ "${{1-}}" = "{quiet or "-"}" ] || echo "{name} $*${{NEEDRESTART_MODE:+ needrestart=$NEEDRESTART_MODE}}" >> "{self.log}"\n')
        path = self.bin / name
        if path.exists():
            path.unlink()
        fake_cmd(path, "#!/bin/sh\n" + head + body)

    def drop(self, name: str) -> None:
        (self.bin / name).unlink()

    def run(self) -> tuple[list[str], list[str]]:
        """(строки человеку, вызовы, меняющие хост); часть обязана вернуть 0 и отдать ход дальше."""
        self.log.write_text("", encoding="utf-8")
        prog = "\n".join([
            "set -euo pipefail", 'log() { echo "LOG $*"; }; ok() { echo "OK $*"; }; warn() { echo "WARN $*"; }',
            'die() { echo "DIE $*"; exit 1; }', PART, f'TIME_OMV_CONFIG="{self.omv}"',
            "".join(f"TIME_{n}_S={self.limit}; " for n in ("READ", "SET", "LISTS", "FETCH", "APT")),
            f'exec 9>"{self.tmp}/lock"', "ensure_time_sync", "echo NEXT"])
        r = subprocess.run(["/bin/bash", "-c", prog], capture_output=True, text=True, timeout=60, input="DUMMY script\n" * 9,
                           env={"PATH": str(self.bin)})
        assert r.returncode == 0 and r.stderr == "", r.stdout + r.stderr
        said = r.stdout.splitlines()
        assert said[-1] == "NEXT", said
        calls = self.log.read_text(encoding="utf-8").splitlines()
        assert not [c for c in calls if c.startswith("LEAK")], calls
        return said[:-1], calls

    def slept(self) -> int:
        p = self.state / "slept"
        return int(p.read_text(encoding="utf-8")) if p.exists() else 0


def _one(said: list[str], tag: str, *words: str) -> None:
    assert len(said) == 1 and said[0].startswith(tag + " ") and all(w in said[0] for w in words), said


# ── ничего не менять ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("ntp, can", [("yes", "yes"), ("no", "no")], ids=["service", "own-program"])
def test_a_synchronized_host_is_left_alone_silently(tmp_path, ntp, can):
    assert _Host(tmp_path, sync="yes", ntp=ntp, can=can, omv=True, packages={"chrony": "installed"}).run() == ([], [])


def test_a_service_turned_off_a_while_ago_is_turned_on_though_the_clock_is_still_called_synchronized(tmp_path):
    """Ядро снимает признак сверки часами позже: молчание оставило бы хост без службы времени."""
    said, calls = _Host(tmp_path, sync="yes", ntp="no", can="yes").run()
    _one(said, "OK", "включил")
    assert calls == ["timedatectl set-ntp true"], calls


@pytest.mark.parametrize("kw", [{"active": ("ntpd.service",)}, {"virt": "lxc"}], ids=["own-program", "container"])
def test_a_synchronized_clock_kept_by_someone_else_is_left_alone_silently(tmp_path, kw):
    assert _Host(tmp_path, sync="yes", ntp="no", can="yes", **kw).run() == ([], [])


@pytest.mark.parametrize("program", ["systemctl", "systemd-detect-virt"])
def test_a_synchronized_clock_with_an_unread_neighbour_is_no_warning(tmp_path, program):
    host = _Host(tmp_path, sync="yes", ntp="no", can="yes")
    host.drop(program)
    assert host.run() == ([], [])


@pytest.mark.parametrize("can", ["yes", "no"])
def test_a_container_is_left_alone_silently(tmp_path, can):
    assert _Host(tmp_path, can=can, virt="lxc").run() == ([], [])


def test_a_container_without_timedatectl_is_silent_too(tmp_path):
    host = _Host(tmp_path, virt="docker")
    host.drop("timedatectl")
    assert host.run() == ([], [])


@pytest.mark.parametrize("can", ["yes", "no"], ids=["off", "absent"])
def test_under_omv_nothing_changes_and_the_warning_sends_to_its_interface(tmp_path, can):
    said, calls = _Host(tmp_path, can=can, omv=True).run()
    _one(said, "WARN", "OMV")
    assert calls == [], calls


@pytest.mark.parametrize("omv", [False, True], ids=["plain", "omv"])
def test_a_running_service_that_has_not_synchronized_yet_is_a_line_without_waiting(tmp_path, omv):
    host = _Host(tmp_path, ntp="yes", can="yes", omv=omv)
    said, calls = host.run()
    _one(said, "OK", PENDING)
    assert calls == [] and host.slept() == 0, "после загрузки это обычный вид: ждать нечего"


@pytest.mark.parametrize("can", ["yes", "no"])
@pytest.mark.parametrize("unit", ["chrony.service", "chronyd.service", "ntp.service", "ntpd.service", "ntpsec.service",
                                  "openntpd.service"])
def test_another_running_program_is_not_doubled(tmp_path, unit, can):
    """timedated о ней не знает (NTP=no), но часы ведёт она: вторая служба дёргала бы их в свою сторону."""
    said, calls = _Host(tmp_path, can=can, active=(unit,)).run()
    _one(said, "OK", PENDING)
    assert calls == [], calls


@pytest.mark.parametrize("name", ["chrony", "ntp", "ntpsec", "openntpd"])
def test_another_program_that_does_not_run_is_named_and_kept(tmp_path, name):
    said, calls = _Host(tmp_path, packages={name: "installed"}).run()
    _one(said, "WARN", f"({name})")
    assert calls == [], "пакет systemd-timesyncd снёс бы программу администратора"


def test_a_half_installed_program_counts_and_a_removed_one_does_not(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    said, calls = _Host(tmp_path / "a", packages={"chrony": "half-configured", "ntp": "config-files"}).run()
    _one(said, "WARN", "(chrony)")
    assert calls == []
    _, calls = _Host(tmp_path / "b", packages={"chrony": "config-files", "ntp": "not-installed"}).run()
    assert [c for c in calls if c.startswith("apt-get install")], calls


# ── не узнать ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("body", [None, "exit 1\n", "echo Asia/Yekaterinburg\n", 'echo "NTPSynchronized=no"; echo "NTP=no"\n',
                                  'echo "NTPSynchronized=no"; echo "NTP=maybe"; echo "CanNTP=yes"\n',
                                  'echo "NTPSynchronized=no"; echo "NTP=no"; echo "CanNTP=no"; exit 1\n', HANG],
                         ids=["absent", "refused", "other-words", "no-property", "bad-value", "failed-after-words", "hung"])
def test_an_unread_clock_state_changes_nothing(tmp_path, body):
    host = _Host(tmp_path)
    host.drop("timedatectl")
    if body is not None:
        host.fake("timedatectl", body, quiet="show")
    said, calls = host.run()
    _one(said, "WARN", UNREAD)
    assert calls == [], calls


@pytest.mark.parametrize("program, body", [
    *((p, b) for p in ("systemd-detect-virt", "systemctl", "dpkg-query") for b in (None, "exit 2\n", HANG)),
    ("systemd-detect-virt", "exit 1\n"), ("systemd-detect-virt", "echo none\n"), ("systemctl", "echo inactive\nexit 3\n")])
def test_an_unread_neighbour_changes_nothing(tmp_path, program, body):
    """Контейнер ли это, работает ли и стоит ли чужая программа — не прочиталось: служба не ставится."""
    host = _Host(tmp_path)
    host.drop(program)
    if body is not None:
        host.fake(program, body, quiet={"systemctl": "is-active", "dpkg-query": "-W"}.get(program, "-c"))
    said, calls = host.run()
    _one(said, "WARN", UNREAD)
    assert calls == [], calls


# ── включить и поставить ─────────────────────────────────────────────────────

def test_a_service_that_is_off_is_turned_on(tmp_path):
    host = _Host(tmp_path, can="yes", after=3)
    said, calls = host.run()
    assert calls == ["timedatectl set-ntp true"], calls
    _one(said, "OK")
    assert PENDING not in said[0] and host.slept() == 3, "ждём, только пока не сверились"
    assert host.run() == ([], []), "повтор: часы сверены — молча"


def test_a_service_that_does_not_synchronize_in_seconds_does_not_hold_the_install(tmp_path):
    host = _Host(tmp_path, can="yes", after=0)
    said, calls = host.run()
    _one(said, "OK", PENDING)
    assert calls == ["timedatectl set-ntp true"] and host.slept() == 5, calls
    said, calls = host.run()
    _one(said, "OK", PENDING)
    assert calls == [] and host.slept() == 5, "повтор: служба уже включена — ни вызова, ни ожидания"


@pytest.mark.parametrize("tail", ["exit 1\n", HANG], ids=["refused", "hung"])
def test_a_refused_turn_on_is_a_warning_with_the_command(tmp_path, tail):
    host = _Host(tmp_path, can="yes")
    host.fake("timedatectl", 'if [ "$1" = show ]; then echo "NTPSynchronized=no"; echo "NTP=no"; echo "CanNTP=yes"; exit 0; fi\n'
              + tail, quiet="show")
    said, calls = host.run()
    _one(said, "WARN", "timedatectl set-ntp true")
    assert calls == ["timedatectl set-ntp true"] and host.slept() == 0, calls


def test_a_host_without_any_service_gets_timesyncd(tmp_path):
    host = _Host(tmp_path)
    said, calls = host.run()
    assert [" ".join(c.split()[:2]) for c in calls] == ["apt-get update", "apt-get install", "apt-get install", "systemctl enable"], calls
    lists, fetch, put, on = calls
    assert all(LOCK in c for c in (lists, fetch, put)), calls
    for c in (fetch, put):
        assert "systemd-timesyncd" in c.split() and "--no-remove" in c and "--no-install-recommends" in c, c
    assert "--download-only" in fetch and "--download-only" not in put, calls
    assert all(o in put for o in CONF) and put.endswith("needrestart=l"), put
    assert on == "systemctl enable --now systemd-timesyncd.service", on
    assert [s.split()[0] for s in said] == ["LOG", "OK"] and PENDING not in said[-1], said
    assert host.run() == ([], []), "повтор — молча"


@pytest.mark.parametrize("bad, tail", [("update", "exit 100\n"), ("update", HANG)], ids=["refused", "hung"])
def test_the_package_lists_are_not_judged(tmp_path, bad, tail):
    host = _Host(tmp_path)
    host.fake("apt-get", f'[ "$1" = {bad} ] || exit 0\n{tail}')
    said, calls = host.run()
    assert said[-1].startswith("OK") and calls[-1].startswith("systemctl enable"), (said, calls)


@pytest.mark.parametrize("tail", ["exit 100\n", HANG], ids=["refused", "hung"])
@pytest.mark.parametrize("phase, n", [("fetch", 2), ("put", 3)])
def test_a_package_that_did_not_install_is_a_warning_and_the_run_goes_on(tmp_path, phase, n, tail):
    host = _Host(tmp_path)
    host.fake("apt-get", 'k=put; for a in "$@"; do [ "$a" != --download-only ] || k=fetch; done\n'
              f'[ "$1" = install ] && [ $k = {phase} ] || exit 0\n{tail}')
    said, calls = host.run()
    assert [s.split()[0] for s in said] == ["LOG", "WARN"] and "apt-get install systemd-timesyncd" in said[-1], said
    assert len(calls) == n and all(c.startswith("apt-get") for c in calls), "не встал — включать нечего"
    assert host.slept() == 0


@pytest.mark.parametrize("tail", ["exit 1\n", HANG], ids=["refused", "hung"])
def test_an_installed_service_that_did_not_turn_on_is_a_warning(tmp_path, tail):
    host = _Host(tmp_path)
    host.fake("systemctl", 'if [ "$1" = is-active ]; then shift; for u in "$@"; do echo inactive; done; exit 3; fi\n' + tail,
              quiet="is-active")
    said, _ = host.run()
    assert [s.split()[0] for s in said] == ["LOG", "WARN"] and "systemctl enable" in said[-1], said


# ── пути вызова: обе роли, первая установка, перенастройка, обновление ───────

def _server_reconfigure(tmp: Path) -> list[str]:
    return test_reconfigure_no_token._Host(tmp, token=True).reconfigure()


def _update(role: str):
    def go(tmp: Path) -> list[str]:
        r, calls = test_parts_lifecycle._env_steps(tmp, role=role)
        assert r.returncode == 0, r.stderr
        return calls
    return go


@pytest.mark.parametrize("path, before, after", [
    (lambda t: test_parts_first_run._run(t, "server", "--first-run"), "ensure_fw_tools", "ensure_awg_kernel"),
    (lambda t: test_gateway_first_run.run(t).names(), "ensure_fw_tools", "ensure_awg_kernel"),
    (_server_reconfigure, "ensure_fw_tools", "parts_users"),
    (lambda t: test_reconfigure_gw_join.run(t).names(), "ensure_fw_tools", "ensure_awg_kernel"),
    (_update("server"), "ensure_ping", "install_unit"),
    (_update("gateway"), "ensure_ping", "install_unit"),
], ids=["install-server", "install-gateway", "reconfigure-server", "reconfigure-gateway", "update-server", "update-gateway"])
def test_every_path_takes_the_step_once_in_its_place(tmp_path, path, before, after):
    """Установка — после пола ОС и раньше сборки ядра (она ходит по TLS); обновление — раньше юнитов и сторожа."""
    steps = path(tmp_path)
    assert steps.count("ensure_time_sync") == 1, steps
    assert steps.index(before) < steps.index("ensure_time_sync") < steps.index(after), steps
