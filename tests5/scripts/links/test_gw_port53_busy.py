"""Кого скрипт обвязки шлюза называет держателем порта 53 (install/routing-gw-setup.sh, `port53_busy`,
`port53_refuse`).

Порядок строк `ss` непостоянен: назван самый близкий к локальной сети чужой слушатель — на адресе шлюза, затем на
всех адресах, затем на 127.0.0.1. Адрес идёт первым полем: имя процесса может быть с пробелом. `*` в итоге — 0.0.0.0.

Прогон — фрагмент скрипта под bash с подставными ss и systemctl.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
LAN_ADDR = "192.168.1.10"


def _fn(name: str) -> str:
    src = (ROOT / "install" / "routing-gw-setup.sh").read_text(encoding="utf-8")
    start = src.index(f"{name}() {{")
    return src[start:src.index("\n}\n", start) + 3]


def _line(loc: str, name: str, pid: int) -> str:
    return f'UNCONN 0 0 {loc}:53 0.0.0.0:* users:(("{name}",pid={pid},fd=4))'


def _run(tmp_path: Path, *lines: str) -> tuple[str, str]:
    fake = tmp_path / "fake"
    fake.mkdir()
    (tmp_path / "ss.out").write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
    (fake / "ss").write_text(f'#!/bin/sh\ncat "{tmp_path / "ss.out"}"\n', encoding="utf-8")
    (fake / "systemctl").write_text("#!/bin/sh\necho 4242\n", encoding="utf-8")
    for prog in ("ss", "systemctl"):
        (fake / prog).chmod(0o755)
    prog = ('set -euo pipefail\nlan_fail() { :; }\nDNS_UNIT=awg-gw-dns.service\n'
            f'LAN_ADDR={LAN_ADDR}\nLAN_HOLDER=""\nLAN_HOLDER_ADDR=""\n'
            + "".join(_fn(n) for n in ("dns_main_pid", "port53_list", "port53_foreign", "port53_busy",
                                       "port53_refuse"))
            + '_busy="$(port53_busy)"\n[ -z "$_busy" ] || port53_refuse "$_busy"\n'
            + 'printf "%s|%s\\n" "$LAN_HOLDER" "$LAN_HOLDER_ADDR"\n')
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{fake}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    name, _, addr = r.stdout.strip().rpartition("|")
    return name, addr


def test_the_gateway_address_is_named_before_the_loopback_whatever_the_order(tmp_path):
    got = _run(tmp_path, _line("127.0.0.1", "named", 77), _line(LAN_ADDR, "pihole-FTL", 88))
    assert got == ("pihole-FTL", LAN_ADDR), got


def test_all_addresses_come_before_the_loopback_and_are_called_0_0_0_0(tmp_path):
    got = _run(tmp_path, _line("127.0.0.1", "named", 77), _line("*", "resolved", 99))
    assert got == ("resolved", "0.0.0.0"), got


def test_a_name_with_a_space_is_kept_whole(tmp_path):
    got = _run(tmp_path, _line(LAN_ADDR, "my resolver", 88))
    assert got == ("my resolver", LAN_ADDR), got


def test_our_own_instance_is_nobody_in_the_way(tmp_path):
    got = _run(tmp_path, _line("127.0.0.1", "dnsmasq", 4242), _line(LAN_ADDR, "dnsmasq", 4242))
    assert got == ("", ""), got
