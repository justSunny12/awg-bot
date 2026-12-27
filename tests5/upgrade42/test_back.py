"""Полный дубль 4.2.0 и его возврат: настоящие скрипты над временным корнем, systemctl и nft — подставные с памятью."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests5.kit.arch import ROOT
from tests5.kit.shell import brew_tool, fake_cmd, sh_func
from tests5.kit.shkit import rewrite

LIB = ROOT / "install" / "lib"
AWG = "/etc/amnezia/amneziawg"
LISTS = "/etc/dnsmasq.d/awgbot-routing.conf"
NEW = "/opt/awg-bot/.venvs/new"
U42 = "/var/lib/awg-u42"
UNITS = "/etc/systemd/system"
SOCKET = f"{UNITS}/ssh.socket.d/awg-bot.conf"
GUARD = "/etc/nftables.d/awg-bot-guard.nft"
TABLES = ("awg_u42", "awg_bot_drop", "awg_bot_route", "awg_bot_dns", "awg_bot_acct", "awg_lan_map")
NEW_UNITS = ("awg-core", "awg-agent", "awg-bot-guard", "awg-gw-guard", "awgbot-dns", "awg-gw-dns")

# память systemd — файлами: on/<юнит> — слово is-enabled, up/<юнит> — работает; broken — строки, на которых вызов отказывает
SYSTEMCTL = '''
S="{state}"; echo "systemctl $*" >> "$S/calls"
[ ! -e "{armed}" ] || echo "systemctl $*" >> "$S/armed-calls"
if grep -qxF "systemctl $*" "$S/broken" 2>/dev/null; then exit 1; fi
[ "$1" != --no-block ] || shift
verb="$1"; shift
case "$verb" in
    is-enabled) cat "$S/on/$1" 2>/dev/null || {{ echo not-found; exit 4; }} ;;
    is-active) if [ -e "$S/up/$1" ]; then echo active; else echo inactive; exit 3; fi ;;
    enable) echo enabled > "$S/on/$1" ;;
    disable) if [ -e "$S/on/$1" ]; then echo disabled > "$S/on/$1"; fi ;;
    start|restart) : > "$S/up/$1" ;;
    stop) rm -f "$S/up/$1" ;;
    list-units) for u in "$S"/up/awg-link@* "$S"/up/awg-quick@*; do
                    [ ! -e "$u" ] || echo "${{u##*/}} loaded active exited x"; done ;;
esac
'''


class Box:
    """Хост 4.2.0 под временным корнем."""

    def __init__(self, tmp: Path, role: str) -> None:
        self.role, self.root, self.state, self.bin = role, Path(os.path.realpath(tmp)) / "fs", tmp / "state", tmp / "bin"
        for d in (self.state / "on", self.state / "up", self.bin):
            d.mkdir(parents=True)
        fake_cmd(self.bin / "systemctl", SYSTEMCTL.format(state=self.state, armed=self.at(f"{U42}/armed")))
        fake_cmd(self.bin / "systemd-run", f'echo "systemd-run $*" >> "{self.state}/calls"\n')
        fake_cmd(self.bin / "nft", f'echo "nft $*" >> "{self.state}/calls"\n')
        fake_cmd(self.bin / "chown", f'echo "chown $*" >> "{self.state}/calls"\n')
        self.tar()
        self.lib = tmp / "lib"
        self.lib.mkdir()
        for name in ("upgrade42-prev.sh", "upgrade42-back.sh"):
            (self.lib / name).write_text(rewrite((LIB / name).read_text(encoding="utf-8"), self.root), encoding="utf-8")
        self.put("/opt/awg-bot/awg-bot.sh", "4.2.0", 0o755)
        self.put("/opt/awg-bot/.venvs/old/bin/python", "old")
        self.put(f"{NEW}/bin/python", "new")
        self.put("/opt/awg-bot/.u42-code/awg-bot.sh", "5.0.0")
        self.at("/opt/awg-bot/venv").symlink_to(".venvs/old")
        self.put("/etc/awg-bot/env", "BOT_TOKEN=DUMMY", 0o600)
        self.put("/var/lib/awg-bot/bot.db", "base 4.2.0", 0o600)
        self.put("/var/lib/awg-bot/backups/one.enc", "copy")
        self.put(f"{AWG}/awg0.conf", "peers of 4.2.0", 0o600)
        self.unit("awg-bot.service", "enabled", up=False)
        self.unit("dnsmasq.service", "enabled")
        if role == "server":
            self.put(LISTS, "lists")
            self.put("/etc/nftables.conf", "include")
            self.put(GUARD, "table")
            self.put(SOCKET, "ListenStream=2222")
            self.put("/root/gw-awglink.conf", "side")
            self.unit("awg-bot-routing.service", "enabled")
            self.unit("awg-link@awglink.service", "enabled")
            self.unit("nftables.service", "enabled")
            self.unit("ssh.socket", "enabled")
        else:
            self.put("/etc/awg-gw/link.txn", "done")
            self.put("/etc/dnsmasq.d/awg-gw.conf", "gw")
            self.unit("awg-link-gw.service", "enabled")

    def tar(self) -> None:
        """Настоящий GNU tar; `broken_tar` ставит на его место отказ."""
        (self.bin / "tar").symlink_to(brew_tool("gtar") or shutil.which("tar") or "tar")

    def broken_tar(self) -> None:
        (self.bin / "tar").unlink()
        fake_cmd(self.bin / "tar", "exit 2\n")

    def at(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def put(self, path: str, text: str, mode: int = 0o644) -> None:
        self.at(path).parent.mkdir(parents=True, exist_ok=True)
        self.at(path).write_text(text, encoding="utf-8")
        self.at(path).chmod(mode)

    def unit(self, name: str, on: str, up: bool = True) -> None:
        self.put(f"{UNITS}/{name}", "text of 4.2.0")
        (self.state / "on" / name).write_text(f"{on}\n")
        if up:
            (self.state / "up" / name).touch()

    def run(self, *argv: str) -> subprocess.CompletedProcess[str]:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}
        return subprocess.run(["bash", *argv], env=env, capture_output=True, text=True, timeout=60)

    def make(self, awg: str = AWG, lists: str = LISTS) -> subprocess.CompletedProcess[str]:
        # форма каталога здесь не судит о временном корне: случаи отказа зовут её настоящей (`form`)
        paths = [f"{self.root}{p}" if p else "" for p in (awg, lists if self.role == "server" else "", NEW)]
        form = rewrite(sh_func((LIB / "prevhost.sh").read_text(encoding="utf-8"), "prev_data_dir_ok"), self.root)
        return self.run("-c", f'set -euo pipefail\n{form}\n. "{self.lib}/upgrade42-prev.sh"\n'
                        'u42_prev_make "$@" || { echo "$U42_WHY"; exit 9; }', "x", self.role, *paths)

    def back(self) -> subprocess.CompletedProcess[str]:
        (self.state / "calls").write_text("")
        return self.run(str(self.at(f"{U42}/back.sh")))

    @property
    def calls(self) -> list[str]:
        return (self.state / "calls").read_text().replace(str(self.root), "").splitlines()

    def said(self, word: str) -> list[str]:
        return [c for c in self.calls if c.startswith(word)]

    def tree(self) -> dict[str, tuple[int, str]]:
        """Всё под корнем, кроме каталога переноса: путь → режим и содержимое."""
        out: dict[str, tuple[int, str]] = {}
        for p in sorted(self.root.rglob("*")):
            name = f"/{p.relative_to(self.root)}"
            if not name.startswith((U42, f"{UNITS}/awg-u42-back", NEW, "/opt/awg-bot/.u42-code")):
                out[name] = (p.lstat().st_mode, os.readlink(p) if p.is_symlink() else "" if p.is_dir() else p.read_text())
        return out

    def systemd(self) -> dict[str, str]:
        """Что включено и что работает; своя служба возврата и имена 5.0.0 — не в счёт."""
        return {**{f"on {p.name}": p.read_text().strip() for p in (self.state / "on").iterdir()
                   if "u42" not in p.name and p.name.partition(".")[0] not in NEW_UNITS},
                **{f"up {p.name}": "" for p in (self.state / "up").iterdir()
                   if p.name.partition(".")[0] not in ("awg-bot-guard", "awg-gw-guard")}}

    def switch(self) -> None:
        """Переключение дошло до середины: код, база, настройки и юниты — уже 5.0.0."""
        shutil.rmtree(self.at("/opt/awg-bot/.venvs/old"))
        self.at("/opt/awg-bot/venv").unlink()
        self.at("/opt/awg-bot/venv").symlink_to(".venvs/new")
        self.put("/opt/awg-bot/awg-bot.sh", "5.0.0", 0o755)
        self.put("/opt/awg-bot/only-5.txt", "5.0.0")
        self.at("/etc/awg-bot/env").unlink()
        self.put("/etc/awg-bot/core/bot.env", "BOT_TOKEN=DUMMY")
        self.put("/var/lib/awg-bot/bot.db", "base 5.0.0")
        self.put("/var/lib/awg-bot/bot.db-wal", "journal 5.0.0")
        self.put("/var/lib/awg-core/state", "5.0.0")
        self.put("/var/lib/awg-bot-ui/state", "5.0.0")
        self.put(f"{AWG}/awg0.conf", "peers of 5.0.0")
        for name in NEW_UNITS:
            self.unit(f"{name}.service", "enabled")
        self.put(f"{UNITS}/awg-bot.service", "text of 5.0.0")
        self.put(f"{UNITS}/awg-bot.target", "5.0.0")
        (self.state / "on" / "dnsmasq.service").write_text("disabled\n")
        (self.state / "up" / "dnsmasq.service").unlink()
        if self.role == "server":
            self.put(SOCKET, "ListenStream=0.0.0.0:2222")
            self.at(LISTS).unlink()
            self.put("/root/gw-awglink2.conf", "new side")
            (self.state / "on" / "nftables.service").write_text("disabled\n")
        else:
            self.put("/etc/dnsmasq.d/awg-gw-more.conf", "5.0.0")
            shutil.rmtree(self.at("/etc/awg-gw"))


@pytest.fixture(params=("server", "gateway"))
def box(tmp_path, request) -> Box:
    return Box(tmp_path, request.param)


@pytest.fixture
def server(tmp_path) -> Box:
    return Box(tmp_path, "server")


def _made(box: Box) -> None:
    got = box.make()
    assert got.returncode == 0, got.stdout + got.stderr


def test_the_return_leaves_the_host_as_it_was_before_the_switch(box):
    files, units = box.tree(), box.systemd()
    _made(box)
    assert box.tree() == files, "дубль тронул 4.2.0"
    box.switch()
    got = box.back()
    assert got.returncode == 0, got.stdout + got.stderr
    assert box.tree() == files
    assert box.systemd() == {**units, "up awg-bot.service": ""}
    assert not box.at(f"{U42}/armed").exists()
    assert (box.state / "on/awg-u42-back.service").read_text().strip() == "disabled"


def test_the_double_is_closed_and_leaves_out_the_copies_and_the_transfer_itself(box):
    _made(box)
    prev = box.at(f"{U42}/prev")
    assert prev.stat().st_mode & 0o777 == 0o700 and (prev / "files.tar").stat().st_mode & 0o077 == 0
    names = box.run("-c", f'tar -tf "{prev}/files.tar"').stdout
    assert "var/lib/awg-bot/bot.db" in names and ".venvs/old/bin/python" in names
    assert not re.search(r"backups|\.venvs/new|\.u42-code", names)


def test_the_mark_is_the_last_thing_the_double_leaves(box):
    """С отметкой загрузка системы начнёт с возврата, поэтому до неё обязано лечь всё, что ему нужно."""
    (box.state / "broken").write_text("systemctl enable awg-u42-back.service\n")
    assert box.make().returncode == 9
    assert not box.at(f"{U42}/armed").exists()


@pytest.mark.parametrize("awg, lists", [("/etc", LISTS), ("/root", LISTS), (AWG, "/etc/passwd"), (AWG, "/etc/dnsmasq.d/../x.conf")])
def test_a_path_the_return_must_not_erase_is_refused(server, awg, lists):
    assert server.make(awg, lists).returncode == 9
    assert not server.at(f"{U42}/armed").exists() and not server.at(f"{U42}/prev").exists()


def test_a_leftover_of_the_last_attempt_is_refused(box):
    _made(box)
    assert box.make().returncode == 9
    assert box.at(f"{U42}/armed").exists()


@pytest.mark.parametrize("done", [True, False])
def test_nothing_is_returned_after_success_or_without_the_mark(box, done):
    _made(box)
    box.switch()
    if done:
        box.at(f"{U42}/COMMIT").touch()
    else:
        box.at(f"{U42}/armed").unlink()
    files = box.tree()
    assert box.back().returncode == 0
    assert box.tree() == files and not [c for c in box.calls if not c.startswith("systemd-run ")]


def test_a_spoilt_double_is_not_laid_over_the_host(box):
    _made(box)
    box.switch()
    files = box.tree()
    with open(box.at(f"{U42}/prev/files.tar"), "ab") as f:
        f.write(b"x")
    assert box.back().returncode == 1
    assert box.tree() == files and not box.calls
    assert box.at(f"{U42}/armed").exists()


def test_the_return_leaves_nothing_built_for_the_new_version(box):
    """После перезагрузки терминала, который убирает собранное, нет, а в собранном — новая база с токеном."""
    built = (f"{U42}/stage/files/bot.db", f"{U42}/facts/units", f"{U42}/release.tgz", f"{U42}/release.tgz.sig")
    _made(box)
    for path in built:
        box.put(path, "DUMMY", 0o600)
    box.switch()
    box.broken_tar()
    assert box.back().returncode == 1
    assert all(box.at(p).exists() for p in built), "возврат не кончен, а собранное тронуто"
    (box.bin / "tar").unlink()
    box.tar()
    assert box.back().returncode == 0
    assert not [p for p in built if box.at(p).exists()] and not box.at(f"{U42}/stage").exists()
    assert box.at(f"{U42}/prev").is_dir() and box.at(f"{U42}/report.txt").is_file()


def test_an_interrupted_return_starts_again_from_the_double(box):
    files = box.tree()
    _made(box)
    box.switch()
    box.broken_tar()
    assert box.back().returncode == 1
    assert box.at(f"{U42}/armed").exists()
    assert not box.said("systemctl --no-block"), "4.2.0 запущена поверх половины файлов"
    assert box.at("/var/lib/awg-bot/backups/one.enc").read_text() == "copy"
    (box.bin / "tar").unlink()
    box.tar()
    assert box.back().returncode == 0
    assert box.tree() == files


def test_the_kernel_tables_of_the_new_version_go_before_the_old_version_starts(server):
    _made(server)
    server.switch()
    server.back()
    calls = server.calls
    started = min(n for n, c in enumerate(calls) if c.startswith("systemctl --no-block"))
    for table in TABLES:
        assert calls.index(f"nft delete table inet {table}") < started
    assert calls.index(f"nft -f {GUARD}") < started
    assert "chown -R -h root:root /var/lib/awg-bot/backups" in calls


def test_the_table_of_protection_goes_when_the_old_version_had_none(server):
    server.at(GUARD).unlink()
    _made(server)
    server.switch()
    server.put(GUARD, "table of 5.0.0")
    server.back()
    assert "nft delete table inet awg_bot_guard" in server.calls and not server.said("nft -f")


@pytest.mark.parametrize("changed, up, does", [(True, True, ["restart"]), (True, False, ["restart"]), (False, True, []), (False, False, ["start"])])
def test_the_login_socket_listens_again_and_is_not_touched_in_vain(server, changed, up, does):
    """Прежний файл мог вернуть прошлый, оборванный возврат, а сокет — остаться стоять: вход по SSH закрыт."""
    _made(server)
    server.switch()
    if not changed:
        server.put(SOCKET, "ListenStream=2222")
    if not up:
        (server.state / "up/ssh.socket").unlink()
    server.back()
    assert [c for c in server.said("systemctl --no-block") if "ssh.socket" in c] == [f"systemctl --no-block {d} ssh.socket" for d in does]


def test_the_bot_starts_when_the_return_can_no_longer_be_repeated(box):
    """Повтор возврата кладёт базу из дубля: записанное ботом до снятия отметки пропало бы."""
    _made(box)
    box.switch()
    box.back()
    armed = (box.state / "armed-calls").read_text().splitlines()
    for call in ("systemctl --no-block start awg-bot.service", "systemctl disable awg-u42-back.service"):
        assert call in box.calls and call not in armed
    assert [c for c in armed if c.startswith("systemctl --no-block")], "прочие службы — до снятия: их запуск повторить можно"


def test_a_bot_that_was_not_accepted_is_in_the_report(server):
    _made(server)
    server.switch()
    (server.state / "broken").write_text("systemctl --no-block start awg-bot.service\n")
    got = server.back()
    assert got.stdout == server.at(f"{U42}/report.txt").read_text() and "start awg-bot.service" in got.stdout.splitlines()[-1]


def test_the_common_rules_service_is_never_started(server):
    """Она при запуске стирает все правила хоста."""
    _made(server)
    server.switch()
    (server.state / "up/nftables.service").unlink()
    server.back()
    assert not [c for c in server.said("systemctl --no-block") if "nftables" in c]


def test_a_unit_that_kept_working_is_not_restarted_and_the_bot_is_last(server):
    _made(server)
    server.switch()
    server.back()
    started = server.said("systemctl --no-block")
    assert not [c for c in started if "awg-link@awglink" in c]
    assert started[-1] == "systemctl --no-block start awg-bot.service"


@pytest.mark.parametrize("why", ["", "слова шага"])
def test_the_report_names_the_reason_and_what_came_back_wrong(server, why):
    _made(server)
    server.switch()
    if why:
        server.put(f"{U42}/why", why)
    (server.state / "broken").write_text("systemctl enable nftables.service\n")
    got = server.back()
    report = server.at(f"{U42}/report.txt").read_text()
    assert got.returncode == 0 and report == got.stdout
    assert why in report and "nftables.service" in report
    assert why or len(report.splitlines()[0]) > 40, "причина не названа"


def test_the_return_is_ordered_before_everything_it_changes(box):
    _made(box)
    unit = box.at(f"{UNITS}/awg-u42-back.service").read_text()
    before = set(" ".join(re.findall(r"^Before=(.*)$", unit, re.M)).split())
    assert {f"{n}.service" for n in (*NEW_UNITS, "awg-bot", "awg-bot-routing", "awg-link-gw", "nftables", "dnsmasq")} <= before
    assert {"network-pre.target", "ssh.socket"} <= before
    assert f"ConditionPathExists={box.root}{U42}/armed" in unit


def test_a_reboot_after_success_schedules_the_cleaning_and_returns_nothing(box):
    """Удача отмечена, уборку оборвала перезагрузка: дубль с ключами и токеном лежал бы бессрочно. Уборка — своей
    службой после загрузки (она запускает бота, а юнит возврата стоит раньше сети), файлы — нынешние."""
    _made(box)
    box.switch()
    box.put(f"{U42}/COMMIT", "")
    now = box.tree()
    unit = box.at(f"{UNITS}/awg-u42-back.service").read_text()
    assert "/COMMIT" not in unit, "условие юнита не пустит его после удачи"
    (box.state / "calls").write_text("")
    _bash, script, role = re.findall(r"^ExecStart=(.*)$", unit, re.M)[0].split()
    got = box.run(script, role)
    assert got.returncode == 0 and box.tree() == now, got.stderr
    call, = box.calls
    assert call.startswith("systemd-run ") and "--on-active=" in call and call.endswith(f"awg-bot.sh __u42 after {box.role}")
    # systemd-run ждёт запуска таймера, а обычный таймер — sysinit.target, который ждёт этот юнит: загрузка стояла бы
    # без сети весь срок юнита (доказано на ВМ)
    assert "--timer-property=DefaultDependencies=no" in call.split()


def test_a_dropped_double_leaves_no_secret_and_no_service(box):
    _made(box)
    got = box.run("-c", f'set -euo pipefail\n. "{box.lib}/upgrade42-prev.sh"\nu42_prev_drop')
    assert got.returncode == 0, got.stderr
    assert not list(box.at(U42).iterdir()) and not box.at(f"{UNITS}/awg-u42-back.service").exists()
