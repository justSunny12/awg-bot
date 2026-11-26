"""Пол ОС по сборке dnsmasq: `ensure_resolver_sets` в awg-bot.sh.

Резолвер пользователей кладёт адреса ответов в наборы nftables (`nftset=`),
и это умеет только dnsmasq, собранный с nftset: Debian 12+, Ubuntu 24.04+.
Установщик и обновление проверяют это до любых изменений. Функция берётся из
текста скрипта и гоняется с подставными `dnsmasq` и `/etc/os-release`.

Цена ошибки: хост принят, код подменён, а VPN-транзит молча не поднимается —
о причине человек узнал бы от самопроверки после обновления.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat

pytestmark = pytest.mark.unit

NFTSET = ("Dnsmasq version 2.91  Copyright (c) 2000-2025 Simon Kelley\n"
          "Compile time options: IPv6 GNU-getopt DBus no-UBus i18n IDN2 DHCP DHCPv6 no-Lua TFTP conntrack ipset "
          "nftset auth DNSSEC loop-detect inotify dumpfile\n")
NO_NFTSET = NFTSET.replace(" nftset ", " no-nftset ")


def _fn(name: str) -> str:
    m = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", flat(), re.M | re.S)
    assert m, f"в awg-bot.sh нет функции {name}"
    return m.group(0)


class _Box:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()

    def dnsmasq(self, version: str) -> None:
        p = self.bin / "dnsmasq"
        p.write_text("#!/bin/sh\n[ \"$1\" = --version ] && printf '%s' \"$DNSMASQ_V\"\n", encoding="utf-8")
        p.chmod(0o755)
        self._v = version

    def run(self, os_id: str = "", version: str = "") -> subprocess.CompletedProcess:
        rel = self.tmp / "os-release"
        rel.write_text(f'ID={os_id}\nVERSION_ID="{version}"\n' if os_id else "", encoding="utf-8")
        body = _fn("ensure_resolver_sets").replace("/etc/os-release", str(rel))
        prog = ("set -u\n"
                "die() { echo \"DIE: $*\" >&2; exit 7; }\nwarn() { echo \"WARN: $*\"; }\n"
                + body + "\nensure_resolver_sets && echo ok\n")
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "DNSMASQ_V": getattr(self, "_v", "")}
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, env=env, timeout=30)


@pytest.fixture()
def box(tmp_path):
    return _Box(tmp_path)


def test_a_dnsmasq_built_with_nftset_passes_whatever_the_system_says(box):
    box.dnsmasq(NFTSET)
    r = box.run("ubuntu", "22.04")                       # стоит сборка с nftset — система не спрашивается
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


def test_a_dnsmasq_built_without_nftset_is_refused_with_the_floor_named(box):
    box.dnsmasq(NO_NFTSET)
    r = box.run("ubuntu", "24.04")
    assert r.returncode == 7 and "без поддержки nftset" in r.stderr and "Ubuntu 24.04+" in r.stderr, r.stderr
    assert "ok" not in r.stdout


@pytest.mark.parametrize("os_id, version", [("ubuntu", "24.04"), ("ubuntu", "24.10"), ("ubuntu", "26.04"),
                                            ("debian", "12"), ("debian", "13")])
def test_without_dnsmasq_a_system_at_or_above_the_floor_passes(box, os_id, version):
    r = box.run(os_id, version)
    assert r.returncode == 0 and r.stdout.strip() == "ok", (os_id, version, r.stdout, r.stderr)


@pytest.mark.parametrize("os_id, version", [("ubuntu", "22.04"), ("ubuntu", "20.04"), ("debian", "11"), ("debian", "10")])
def test_without_dnsmasq_a_system_below_the_floor_is_refused_before_anything_changes(box, os_id, version):
    r = box.run(os_id, version)
    assert r.returncode == 7 and "без поддержки nftset" in r.stderr, (os_id, version, r.stderr)


def test_an_unknown_system_without_dnsmasq_is_let_through(box):
    """Иная система: сборку проверит сама функция, когда dnsmasq появится, а до
    того — самопроверка транзита словами; отказывать вслепую нечем."""
    r = box.run("fedora", "40")
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


def test_a_dnsmasq_that_does_not_name_its_build_is_a_warning_not_a_refusal(box):
    box.dnsmasq("Dnsmasq version 2.91\n")
    r = box.run("ubuntu", "22.04")
    assert r.returncode == 0 and "WARN:" in r.stdout and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


def test_the_check_runs_before_anything_is_put_on_the_host():
    """Первая установка сервера и шлюза: проверка — первой, до ядра AWG и
    Python (на Ubuntu 22.04 они успели бы встать до отказа); обновление —
    сразу за Python, до сборки ядра и подмены кода."""
    src = flat()
    server = src[src.index('if [[ "$first_run" -eq 1 ]]; then'):]
    assert server.index("ensure_resolver_sets") < server.index("ensure_awg_kernel") < server.index("build_venv")
    gw = src[src.index('if [[ "$role" == "gateway" ]]; then'):]
    assert gw.index("ensure_resolver_sets") < gw.index("ensure_awg_kernel") < gw.index("ensure_venv_ready")
    upd = src[src.index("cmd_update()"):]
    assert upd.index("ensure_python") < upd.index("ensure_resolver_sets") < upd.index("awg-kernel-install.sh")
