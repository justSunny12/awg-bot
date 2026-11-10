"""Скрипты обвязки шлюза и линка к резерву на SIGTERM: копия конфига с ключами не остаётся.

Скрипт, который core снимает по сроку, получает SIGTERM всей группой (через
секунды — SIGKILL). Без своей ловушки на сигнал sh умирает сразу, и ловушка
EXIT, убирающая временную копию конфига, не исполняется: в `/etc/awg-gw`
остаётся `.conf-in.*` с закрытым ключом и PSK линка на постоянном диске.
Поэтому оба скрипта ставят `trap 'exit 143' TERM INT HUP` до первой копии —
выход через exit, ловушка EXIT убирает копию, код 143 (как у снятого сигналом).

Проверяется прогоном под sh (dash, где он есть): режим кладёт копию и
«застревает» на подставной команде, группе процессов уходит SIGTERM — после
выхода копии в каталоге нет, код 143.
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.conftest import SH, fake_cmd

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2] / "install"
GW_SETUP = ROOT / "routing-gw-setup.sh"
RSV_SETUP = ROOT / "reserve-gw-setup.sh"
TRAP = "trap 'exit 143' TERM INT HUP"
CONF = "[Interface]\nPrivateKey = DUMMY-not-a-key\nTable = off\n\n[Peer]\nPublicKey = DUMMY\n"


def _stuck_cmd(bin_dir: Path, name: str, ready: Path, real: str) -> None:
    """Подставная `name`: на файле копии (`.conf-in.*`) отмечает «копия лежит»
    и висит, как зависший шаг; на прочих — настоящая команда."""
    fake_cmd(bin_dir / name,
             'for a in "$@"; do case "$a" in */.conf-in.*) '
             f': > "{ready}"; sleep 30; exit 1 ;; esac; done\n'
             f'exec {real} "$@"\n')


def _term_when_ready(argv, env, ready: Path) -> subprocess.CompletedProcess:
    """Запустить своей группой, дождаться отметки, послать SIGTERM группе (как core)."""
    p = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not ready.exists():
            assert p.poll() is None, f"скрипт вышел до копии: {p.communicate()}"
            assert time.monotonic() < deadline, "скрипт не дошёл до копии конфига"
            time.sleep(0.05)
        os.killpg(p.pid, signal.SIGTERM)
        out, err = p.communicate(timeout=10)
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def _fake_root(bin_dir: Path) -> None:
    fake_cmd(bin_dir / "id", 'echo 0\n')


# ── линк к резерву: --up ─────────────────────────────────────────────────────

def test_the_reserve_link_copy_is_gone_after_a_term_and_the_code_is_143(tmp_path):
    """`--up` кладёт копию конфига в каталог линка и проверяет её; снятие по
    сроку посреди проверки — копии нет, код 143."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_root(bin_dir)
    ready = tmp_path / "copy.ready"
    _stuck_cmd(bin_dir, "grep", ready, "/usr/bin/grep" if Path("/usr/bin/grep").exists() else "/bin/grep")
    conf_dir = tmp_path / "etc"
    src = tmp_path / "rsv.conf"
    src.write_text(CONF, encoding="utf-8")
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "RSV_CONF_DIR": str(conf_dir),
           "RSV_STATE": str(tmp_path / "state" / "rsv.state")}
    done = _term_when_ready([SH, str(RSV_SETUP), "--up", str(src)], env, ready)
    left = sorted(p.name for p in conf_dir.iterdir()) if conf_dir.exists() else []
    assert not [n for n in left if n.startswith(".conf-in.")], f"копия конфига с ключами осталась: {left}"
    assert done.returncode == 143, f"код {done.returncode}: {done.stderr[-300:]}"


# ── обвязка шлюза: копия конфига из аргумента ────────────────────────────────

def _gw_prelude(text: str, etc: Path) -> str:
    """Начало прогона настоящего скрипта: от ловушки сигналов до копии конфига
    из аргумента включительно (каталог /etc/awg-gw — временный)."""
    start = text.index(TRAP)
    copy = text.index('SRC_TAKEN="$(umask 077; mktemp "$GW_ETC/.conf-in.XXXXXX")"')
    end = text.index("\nfi\n", copy) + len("\nfi\n")
    return (f'MODE="link-apply"; SRC_CONF="$1"; GW_ETC="{etc}"; UNIT="/nonexistent"; UNIT_ENV_KEYS=""\n'
            + text[start:end]
            + 'grep -q PrivateKey "$SRC_CONF"\n')          # дальше — первая проверка копии (застрянет)


def test_the_gateway_setup_copy_is_gone_after_a_term_and_the_code_is_143(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_root(bin_dir)
    ready = tmp_path / "copy.ready"
    _stuck_cmd(bin_dir, "grep", ready, "/usr/bin/grep" if Path("/usr/bin/grep").exists() else "/bin/grep")
    etc = tmp_path / "awg-gw"
    src = tmp_path / "link.next"
    src.write_text(CONF, encoding="utf-8")
    prog = tmp_path / "prelude.sh"
    prog.write_text(_gw_prelude(GW_SETUP.read_text(encoding="utf-8"), etc), encoding="utf-8")
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "AWG_GW_LOCK_HELD": "1", "HOST_CONF_DIR": str(tmp_path / "amneziawg")}
    done = _term_when_ready([SH, str(prog), str(src)], env, ready)
    left = sorted(p.name for p in etc.iterdir()) if etc.exists() else []
    assert not [n for n in left if n.startswith(".conf-in.")], f"копия конфига с ключами осталась: {left}"
    assert done.returncode == 143, f"код {done.returncode}: {done.stderr[-300:]}"


@pytest.mark.parametrize("path, copy", [
    (GW_SETUP, 'mktemp "$GW_ETC/.conf-in.XXXXXX"'),
    (RSV_SETUP, 'mktemp "$RSV_CONF_DIR/.conf-in.XXXXXX"'),
], ids=["gw-setup", "reserve-gw-setup"])
def test_the_signal_trap_stands_before_the_copy_of_the_conf(path, copy):
    """Ловушка сигналов — на верхнем уровне скрипта и раньше копии конфига:
    поставленная позже, она не прикрыла бы окно между копией и ловушкой."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert TRAP in lines, f"{path.name}: ловушки сигналов на верхнем уровне нет"
    assert text.index(TRAP) < text.index(copy), f"{path.name}: ловушка сигналов стоит после копии конфига"
