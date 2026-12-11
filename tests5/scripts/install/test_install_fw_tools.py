"""Программы правил хоста на шаге пола ОС: `ensure_fw_tools` в awg-bot.sh.

Сервер берёт `nft` (только `/usr/sbin/nft` — им грузит таблицу защиты юнит при старте системы) и
`iptables`, шлюз — только `nft`. Ставит недостающее только сервер с прочитанной ролью и терминалом;
без терминала (обновление из бота), с непрочитанной ролью и на шлюзе — только проверка; отказ — до
любых изменений хоста. Функции берутся из текста скрипта и гоняются с подставными `apt-get`, `nft`,
`iptables` и терминалом; каталог `/usr/sbin` подменён своим.

Цена ошибки: установка доходит до развёртывания и падает там с чужой причиной («nft отверг
таблицу»); на шлюзе apt ставил бы пакеты в чужое хозяйство, а отказ без iptables не пускал бы шлюз,
которому он не нужен; без терминала пакеты приходили бы на хост молча.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat
from tests5.scripts._parts import _func

pytestmark = pytest.mark.unit

LOCK = "-o DPkg::Lock::Timeout=120"
CONF = ("-o Dpkg::Options::=--force-confdef", "-o Dpkg::Options::=--force-confold")


class _Box:
    """Подставные программы: `have` — стоят в /usr/sbin, `on_path` — только по PATH, `makes` — ложатся
    в /usr/sbin установкой пакетов (подставной apt), `apt_rc` — код установки."""

    def __init__(self, tmp: Path) -> None:
        self.bin, self.sbin = tmp / "bin", tmp / "sbin"
        self.bin.mkdir()
        self.sbin.mkdir()
        self.log, self.envlog = tmp / "apt.log", tmp / "apt-env.log"

    @staticmethod
    def _prog(path: Path, body: str) -> None:
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def run(self, role: str, *, have: tuple[str, ...] = (), on_path: tuple[str, ...] = (), tty: bool = True,
            makes: tuple[str, ...] = (), apt_rc: int = 0, tail: str = "") -> tuple[subprocess.CompletedProcess, list[str]]:
        for name in have:
            self._prog(self.sbin / name, "exit 0\n")
        for name in on_path:
            self._prog(self.bin / name, "exit 0\n")
        made = "".join(f'printf "#!/bin/sh\\nexit 0\\n" > "{self.sbin}/{n}"; /bin/chmod 755 "{self.sbin}/{n}"; '
                       for n in makes)
        self._prog(self.bin / "apt-get", f'echo "$*" >> "{self.log}"\n'
                                         f'echo "${{NEEDRESTART_MODE:-}}" >> "{self.envlog}"\n'
                                         f'case "$1" in install) {made}exit {apt_rc} ;; esac\nexit 0\n')
        funcs = (_func(flat(), "fw_tool_here") + "\n" + _func(flat(), "ensure_fw_tools")).replace("/usr/sbin/",
                                                                                                    f"{self.sbin}/")
        prog = "\n".join(["set -euo pipefail", 'die() { echo "DIE $*" >&2; exit 7; }',
                          "log() { :; }; warn() { :; }",
                          f"tty_here() {{ return {0 if tty else 1}; }}",
                          funcs, f'ensure_fw_tools "{role}" "{tail}" && echo ok'])
        r = subprocess.run(["/bin/bash", "-c", prog], capture_output=True, text=True, timeout=30,
                           env={"PATH": str(self.bin)})
        calls = self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []
        return r, calls

    def apt_env(self) -> list[str]:
        return self.envlog.read_text(encoding="utf-8").splitlines() if self.envlog.exists() else []


@pytest.fixture()
def box(tmp_path):
    return _Box(tmp_path)


@pytest.mark.parametrize("role", ["server", "gateway", ""])
def test_programs_in_place_ask_nothing_of_apt(box, role):
    r, calls = box.run(role, have=("nft", "iptables"), tty=False)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr
    assert calls == [], calls


@pytest.mark.parametrize("role", ["gateway", ""])
def test_a_gateway_or_an_unread_role_needs_only_nft(box, role):
    """iptables шлюзу не обязателен (его правила он ставит, только если программа есть): без него — проходит."""
    r, calls = box.run(role, on_path=("nft",))
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr
    assert calls == [], calls


def test_a_server_takes_nft_only_where_the_boot_unit_calls_it(box):
    """nft только по PATH (не в /usr/sbin) юниту защиты не годится: сервер ставит пакет."""
    r, calls = box.run("server", have=("iptables",), on_path=("nft",), makes=("nft",))
    assert r.returncode == 0, r.stderr
    assert calls[-1].split()[-1] == "nftables", calls


@pytest.mark.parametrize("missing, package", [("nft", "nftables"), ("iptables", "iptables")])
def test_a_server_at_a_terminal_installs_only_the_missing_package(box, missing, package):
    other = "iptables" if missing == "nft" else "nft"
    r, calls = box.run("server", have=(other,), makes=(missing,))
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr
    assert [c.split()[0] for c in calls] == ["update", "install"], calls
    assert calls[1].split()[-1] == package and other not in calls[1].split()[-2:], calls
    assert all(LOCK in c for c in calls), calls
    assert "--no-install-recommends" in calls[1] and all(o in calls[1] for o in CONF), calls
    assert box.apt_env()[-1] == "l", "needrestart не перезапускает чужие службы"


def test_both_missing_go_in_one_install(box):
    r, calls = box.run("server", makes=("nft", "iptables"))
    assert r.returncode == 0, r.stderr
    assert calls[-1].split()[-2:] == ["nftables", "iptables"], calls


def test_a_failed_install_is_a_refusal_with_the_caller_tail(box):
    # apt отказал, хотя программа и легла (сломался чужой пакет в той же транзакции): отказ, а не «прошло»
    r, calls = box.run("server", have=("iptables",), makes=("nft",), apt_rc=100, tail=" — TAIL")
    assert r.returncode == 7 and "ok" not in r.stdout, r.stdout + r.stderr
    assert "nftables" in r.stderr and r.stderr.rstrip().endswith("— TAIL"), r.stderr
    assert [c.split()[0] for c in calls] == ["update", "install"], calls


def test_an_install_that_leaves_the_program_absent_is_a_refusal(box):
    r, _ = box.run("server", have=("nft",))           # apt ответил 0, а iptables так и не появился
    assert r.returncode == 7 and "iptables" in r.stderr, r.stderr


@pytest.mark.parametrize("role, tty", [("server", False), ("gateway", True), ("gateway", False), ("", True)])
def test_without_a_terminal_on_a_gateway_or_with_an_unread_role_it_only_checks(box, role, tty):
    r, calls = box.run(role, have=("iptables",), tty=tty, makes=("nft",), tail=" — TAIL")
    assert r.returncode == 7 and "ok" not in r.stdout, r.stdout + r.stderr
    assert "nft" in r.stderr and "nftables" in r.stderr and r.stderr.rstrip().endswith("— TAIL"), r.stderr
    assert calls == [], "apt без администратора, на шлюзе и при непрочитанной роли не зовётся"


def test_a_server_nft_off_the_boot_path_is_named_by_that_path(box):
    """nft есть, но не там, откуда его берёт юнит защиты: отказ называет нужный путь, а не «программы нет»."""
    r, calls = box.run("server", have=("iptables",), on_path=("nft",), tty=False)
    assert r.returncode == 7 and f"{box.sbin}/nft" in r.stderr, r.stderr
    assert calls == [], calls


def test_the_refusal_names_only_what_is_missing(box):
    r, _ = box.run("server", have=("nft",), tty=False)
    assert r.returncode == 7 and "iptables" in r.stderr and "nftables" not in r.stderr, r.stderr


def _after(src: str, start: str) -> str:
    return src[src.index(start):]


def test_every_entry_checks_before_anything_is_put_on_the_host():
    """Первая установка и перенастройка шлюза — проверка без apt до ядра AWG; первая установка сервера —
    до ядра; перенастройка сервера — до пользователей частей; обновление — до сборки ядра и подмены кода
    (поведение обновления — test_update_fw_tools)."""
    src = flat()
    gw = _after(src, 'if [[ "$role" == "gateway" ]]; then')
    first = gw.index("ensure_fw_tools gateway")
    assert gw.index("ensure_resolver_sets") < first < gw.index("ensure_awg_kernel")
    again = _after(gw[first + 1:], "require_installed")
    assert again.index("ensure_fw_tools gateway") < again.index("ensure_awg_kernel")
    server = _after(src, '        ensure_resolver_sets               # пол ОС')
    assert server.index("ensure_fw_tools server") < server.index("ensure_awg_kernel")
    reconf = _after(src, "        require_installed\n        ensure_fw_tools server")
    assert reconf.index("ensure_fw_tools server") < reconf.index("parts_users")
    upd = _after(src, "cmd_update()")
    assert upd.index("ensure_resolver_sets") < upd.index('ensure_fw_tools "$fw_role"') < upd.index("awg-kernel-install.sh")
