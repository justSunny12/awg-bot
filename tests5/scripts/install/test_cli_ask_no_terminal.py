"""Вопросы awg-bot.sh (`ask`) без терминала.

`setsid awg-bot reconfigure </dev/null` падал на `read … < /dev/tty` строкой
«/dev/tty: No such device or address» кодом 1 — без слова о причине. Туда же
попадала первая установка без терминала, когда адрес хоста не определился
(`configure_topology_auto` → `configure_topology`). Теперь — отказ понятной
строкой до чтения, кодом 1; ответ не придумывается и ничего не записывается.

bash — в новой сессии: управляющего терминала нет, /dev/tty не открывается.
"""
from __future__ import annotations

import fcntl
import os
import select
import subprocess
import termios

import pytest

from tests5.kit.shell import flat
from tests5.scripts._parts import _func
from tests5.scripts.update.test_cli_confirm import _bash

pytestmark = pytest.mark.unit

SRC = flat()
DIE = 'die() { echo "DIE $*" >&2; exit 1; }'
QUIET = 'log() { :; }; ok() { :; }; warn() { :; }; ip() { return 1; }'


def _no_tty(prog: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                          stdin=subprocess.DEVNULL, start_new_session=True, env={"PATH": "/usr/bin:/bin"})


@pytest.fixture(scope="module")
def no_tty():
    if "open" in _no_tty(": </dev/tty && echo open").stdout:
        pytest.skip("в этой среде /dev/tty открывается и без терминала")


def _refused(r: subprocess.CompletedProcess) -> None:
    assert r.returncode == 1, r.stdout + r.stderr
    assert "/dev/tty" not in r.stderr, r.stderr
    died = [ln for ln in r.stderr.splitlines() if ln.startswith("DIE ")]
    assert len(died) == 1 and "нет терминала" in died[0], r.stderr


@pytest.mark.parametrize("default", ["", "10.8.1"], ids=["no-default", "default"])
def test_ask_without_a_terminal_refuses_and_sets_nothing(no_tty, default):
    r = _no_tty("\n".join(["set -euo pipefail", DIE, _func(SRC, "ask"),
                           'v=before', f'ask v "Порт" "{default}"', 'echo "v=$v"']))
    _refused(r)
    assert "v=" not in r.stdout, "ответ придуман"


def test_the_topology_wizard_without_a_terminal_changes_nothing(no_tty, tmp_path):
    conf = tmp_path / "agent"
    conf.mkdir()
    app = conf / "network.yaml"
    text = "network:\n  server_host:          # адрес\n  server_name:\n  server_port: 51820\n"
    app.write_text(text, encoding="utf-8")
    r = _no_tty("\n".join(["set -euo pipefail", DIE, QUIET, f'AGENT_CONF="{conf}"',
                           *(_func(SRC, n) for n in ("ask", "part_owner", "part_run", "part_read", "yaml_get", "yaml_set", "host_ask", "configure_topology")),
                           "configure_topology"]))
    _refused(r)
    assert app.read_text(encoding="utf-8") == text


def test_with_a_terminal_ask_reads_the_answer_from_it():
    """Терминал есть — ответ читается с него. Тот же приём, что у confirm: на macOS с
    системным bash 3.2 он не доходит до чтения и пропускается; на стенде и хостах — bash 5."""
    bash = _bash()
    try:
        master, slave = os.openpty()
    except OSError:
        pytest.skip("pty недоступен")

    def _own_tty():                                      # новая сессия, управляющий терминал — пара pty
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
    try:
        p = subprocess.Popen([bash, "-c", "\n".join([DIE, _func(SRC, "ask"), 'ask v "Порт" 1; echo "v=$v"'])],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, preexec_fn=_own_tty)
        os.write(master, b"51820\n")                    # ответ ждёт в буфере pty до read
        out, err = p.communicate(timeout=20)
        if select.select([master], [], [], 2)[0]:
            os.read(master, 4096)
    finally:
        os.close(slave)
        os.close(master)
    assert out.strip() == "v=51820", out + err
    assert "Порт [1]: " in err, f"вопрос не задан на терминале: {err!r}"
