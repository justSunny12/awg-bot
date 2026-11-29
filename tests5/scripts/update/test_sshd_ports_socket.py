"""`sshd_ports_fact` (install/lib/prevhost.sh): сокет держит systemd — порты называет юнит сокета, `sshd -T` —
только запасным.

Цена ошибки: на Ubuntu 24.04 с сокетом systemd `sshd -T` без /run/sshd падает, и откат говорит «порт sshd по факту
не узнан» — фильтр SSH-доступа строится по порту из настроек, который мог смениться: вход закрыт.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import ROOT, fake_cmd, sh_func, tmp_env

SS_SYSTEMD = 'LISTEN 0 4096 0.0.0.0:22 0.0.0.0:* users:(("systemd",pid=1,fd=50))\n'
SSHD_PID = "4242"
SS_SSHD = f'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid={SSHD_PID},fd=3))\n'


def _run(tmp_path: Path, listen: str, *, sshd_t: str = "", sshd_rc: int = 255, ss: str = SS_SYSTEMD,
         active: int = 1, enabled: int = 0) -> tuple[int, list[str]]:
    """`listen` — порты юнита сокета (`systemctl show -p Listen`), `active`/`enabled` — коды `is-active`/
    `is-enabled` юнита сокета, `ss` — сокеты на прослушке (`SSHD_PID` — настоящий sshd по /proc)."""
    text = (ROOT / "install/lib/prevhost.sh").read_text(encoding="utf-8")
    bin_dir = tmp_path / "bin"
    env = tmp_env(tmp_path, bin_dir)
    out_file = tmp_path / "listen.txt"
    out_file.write_text(listen, encoding="utf-8")
    exe = tmp_path / "proc" / SSHD_PID / "exe"
    exe.parent.mkdir(parents=True)
    exe.symlink_to("/usr/sbin/sshd")
    fake_cmd(bin_dir / "ss", f"printf '%s' '{ss}'\n")
    fake_cmd(bin_dir / "systemctl", f"""case "$1" in
  is-active) exit {active} ;;
  is-enabled) exit {enabled} ;;
  show) cat '{out_file}' ;;
  *) exit 1 ;;
esac
""")
    fake_cmd(bin_dir / "sshd", f"printf '%s' '{sshd_t}'\nexit {sshd_rc}\n")
    script = "\n".join(["set -euo pipefail", f"PROC_DIR='{tmp_path}/proc'", sh_func(text, "sshd_socket_ports"),
                        sh_func(text, "sshd_ports_fact"), "rc=0; sshd_ports_fact || rc=$?; echo \"rc=$rc\""])
    done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)
    lines = done.stdout.split()
    return int(lines[-1].removeprefix("rc=")), lines[:-1]


@pytest.mark.parametrize("listen, ports", [
    ("[::]:22 (Stream)\n", ["22"]),
    ("0.0.0.0:2222 (Stream)\n[::]:2222 (Stream)\n", ["2222"]),
    ("[::]:22 (Stream)\n0.0.0.0:2222 (Stream)\n", ["22", "2222"]),
])
def test_the_ports_come_from_the_socket_unit_even_when_sshd_t_fails(tmp_path, listen, ports):
    assert _run(tmp_path, listen) == (0, ports)


def test_an_empty_socket_unit_falls_back_to_sshd_t(tmp_path):
    assert _run(tmp_path, "", sshd_t="port 2200\n", sshd_rc=0) == (0, ["2200"])


def test_nothing_from_the_unit_and_a_failing_sshd_t_is_unknown(tmp_path):
    assert _run(tmp_path, "") == (1, [])


def test_the_ports_of_the_socket_unit_and_of_the_running_sshd_are_joined(tmp_path):
    assert _run(tmp_path, "[::]:22 (Stream)\n", ss=SS_SYSTEMD + SS_SSHD) == (0, ["22", "2222"])


def test_a_running_socket_unit_that_is_not_enabled_still_names_its_ports(tmp_path):
    assert _run(tmp_path, "0.0.0.0:2200 (Stream)\n", active=0, enabled=1) == (0, ["2200"])


@pytest.mark.parametrize("ss, got", [(SS_SYSTEMD, (1, [])), (SS_SYSTEMD + SS_SSHD, (0, ["2222"]))])
def test_a_socket_unit_neither_running_nor_enabled_is_not_asked(tmp_path, ss, got):
    assert _run(tmp_path, "0.0.0.0:2200 (Stream)\n", ss=ss, active=1, enabled=1) == got
