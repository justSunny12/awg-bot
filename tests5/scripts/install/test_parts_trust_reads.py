"""Граница доверия root ↔ агент на чтении и сборке (awg-bot.sh `part_read`, `part_run`, `agent_tool`;
install/lib/prevhost.sh `prev_code_py_agent`; install/awg-kernel-install.sh кэш исходников; parts.sh `parts_dirs`).

root читает файлы и базу агента от пользователя агента, только обычный файл и с пределом времени; настройки
агента, которые root правит при возврате прежней версии, пишет тоже агент; кэш сборки ядра — каталог root.
getent, runuser и curl — подставные с журналом; ссылки и FIFO на месте файлов — настоящие, во временном
каталоге: цель проверяется на диске, зависание — пределом прогона.

Цена ошибки: агент, подменивший тарбол между сверкой sha256 и сборкой, исполнил бы свой код от root и
поставил бы свой модуль ядра; FIFO на месте отметки жизни повесил бы старт сторожа обновления до предела
юнита; network.yaml, переписанный root, агент больше не прочёл бы — порт SSH ушёл бы в 22.
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, fake_cmd, flat, sh_func
from tests5.scripts.install.test_awg_kernel_manifest import KERNEL, _lock_file, _lock_values, _run_kernel
from tests5.scripts.install.test_parts_dirs import _Root
from tests5.scripts.update.test_rollback_host_state import _Net

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_USER")
SRC = flat()
TARGET = "DUMMY target of a planted link\n"
VER = "3.1.20260812"
BUILT = {"module": VER, "loaded": VER, "tools": VER, "built_tag": "v3.1.20260906", "tools_built": "v3.1.20260812"}


def _bash(prog: str, bin_dir: Path, timeout: int = 20) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=timeout,
                          env={"PATH": f"{bin_dir}:/usr/bin:/bin"})


def _agent_here(bin_dir: Path, log: Path) -> None:
    """Пользователь агента есть (getent), runuser пишет в журнал, кто и что исполняет, и исполняет."""
    bin_dir.mkdir(exist_ok=True)
    fake_cmd(bin_dir / "getent", f'[ "$1" = passwd ] && [ "$2" = "{AGENT}" ] && exit 0\nexit 2\n')
    fake_cmd(bin_dir / "runuser", f'echo "runuser $1 $2 $3 $4 $5" >> "{log}"\n'
                                  f'case "$*" in *"put(SSH_PORT"*) echo "runuser-put $2" >> "{log}" ;; esac\n'
                                  'shift 3\nexec "$@"\n')
    if not (bin_dir / "chown").exists():
        fake_cmd(bin_dir / "chown", "exit 0\n")


def _calls(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


# ── кэш сборки ядра ──────────────────────────────────────────────────────────

def test_the_kernel_cache_is_one_root_folder_for_both_scripts():
    want = core_value("SRC_CACHE_DIR").replace("$CORE_STATE_DIR", core_value("CORE_STATE_DIR"))
    m = re.search(r'^SRC_CACHE="\$\{SRC_CACHE:-([^}]*)\}"', KERNEL.read_text(encoding="utf-8"), re.M)
    assert m and m.group(1) == want, (m and m.group(1), want)
    assert want.startswith(core_value("CORE_STATE_DIR") + "/") and not want.startswith(core_value("DATA_DIR") + "/")
    calls = [ln for ln in SRC.splitlines() if re.search(r'awg-kernel-install\.sh" (install|prune)', ln)]
    assert len(calls) == 3 and all('SRC_CACHE="$SRC_CACHE_DIR"' in ln for ln in calls), calls


def _fetching_host(tmp_path: Path) -> tuple[Path, dict[str, bytes], Path]:
    """Собранный хост с пустым кэшем: install докачивает два тарбола подставным curl."""
    lock = _lock_values(tmp_path)
    blobs = {f"amneziawg-tools-{lock['AWG_TOOLS_TAG'].lstrip('v')}.tar.gz": b"DUMMY tools",
             f"amneziawg-linux-kernel-module-{lock['AWG_MODULE_TAG'].lstrip('v')}.tar.gz": b"DUMMY module"}
    text = _lock_file(tmp_path).read_text(encoding="utf-8")
    text = text.replace(f"AWG_TOOLS_SHA256={lock['AWG_TOOLS_SHA256']}",
                        f"AWG_TOOLS_SHA256={hashlib.sha256(b'DUMMY tools').hexdigest()}")
    text = text.replace(f"AWG_MODULE_SHA256={lock['AWG_MODULE_SHA256']}",
                        f"AWG_MODULE_SHA256={hashlib.sha256(b'DUMMY module').hexdigest()}")
    mine = tmp_path / "mine.lock"; mine.write_text(text, encoding="utf-8")
    bin_dir = tmp_path / "bin"; bin_dir.mkdir(exist_ok=True)
    fake_cmd(bin_dir / "curl",
             'out=""; url=""\n'
             'while [ $# -gt 0 ]; do case "$1" in\n'
             '  -o) out="$2"; shift 2 ;;\n'
             '  --retry|--connect-timeout|--speed-time|--speed-limit) shift 2 ;;\n'
             '  -*) shift ;;\n'
             '  *) url="$1"; shift ;;\n'
             'esac; done\n'
             'case "$url" in *t.tar.gz) printf "DUMMY tools" > "$out" ;; *) printf "DUMMY module" > "$out" ;; esac\n')
    return mine, blobs, bin_dir


def test_planted_links_on_the_tarballs_and_their_partials_leave_their_targets(tmp_path):
    mine, blobs, _ = _fetching_host(tmp_path)
    cache = tmp_path / "cache"; cache.mkdir()
    outside = tmp_path / "outside"; outside.mkdir()
    targets = []
    for name in blobs:
        for tail in ("", ".part"):
            target = outside / f"{name}{tail}"
            target.write_text(TARGET, encoding="utf-8")
            (cache / f"{name}{tail}").symlink_to(target)
            targets.append(target)
    r = _run_kernel(tmp_path, "install", lock=mine, as_root=True, cache=cache, **BUILT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert all(t.read_text(encoding="utf-8") == TARGET for t in targets), "запись root ушла в цель ссылки"
    for name, blob in blobs.items():
        f = cache / name
        assert not f.is_symlink() and f.read_bytes() == blob, name
        assert not (cache / f"{name}.part").exists() and not (cache / f"{name}.part").is_symlink()


def test_a_link_on_the_place_of_the_cache_is_not_followed(tmp_path):
    mine, _, _ = _fetching_host(tmp_path)
    elsewhere = tmp_path / "elsewhere"; elsewhere.mkdir()
    cache = tmp_path / "cache"; cache.symlink_to(elsewhere)
    r = _run_kernel(tmp_path, "install", lock=mine, as_root=True, cache=cache, **BUILT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert list(elsewhere.iterdir()) == [], "тарбол лёг по ссылке на месте кэша"


@pytest.mark.parametrize("how", ["folder", "link"])
def test_the_former_cache_in_the_agent_folder_is_removed_and_not_followed(tmp_path, how):
    root = _Root(tmp_path)
    root.data.mkdir(parents=True)
    outside = tmp_path / "outside"; outside.mkdir()
    (outside / "keep.tar.gz").write_text(TARGET, encoding="utf-8")
    old = root.data / "awg-src"
    if how == "folder":
        old.mkdir()
        (old / "amneziawg-tools-DUMMY.tar.gz").symlink_to(outside / "keep.tar.gz")
        (old / "inner").symlink_to(outside)
    else:
        old.symlink_to(outside)
    r = root.run()
    assert r.returncode == 0, r.stderr
    assert not old.exists() and not old.is_symlink()
    assert (outside / "keep.tar.gz").read_text(encoding="utf-8") == TARGET
    assert not [p for _, paths in root.chowns() for p in paths if core_value("CORE_STATE_DIR") in p]


# ── чтение файлов агента ─────────────────────────────────────────────────────

def _reader(tmp_path: Path, *lines: str) -> str:
    conf = tmp_path / "etc" / "agent"; conf.mkdir(parents=True, exist_ok=True)
    data = tmp_path / "data"; data.mkdir(exist_ok=True)
    return "\n".join(["set -euo pipefail", f'AGENT_CONF="{conf}"; DATA_DIR="{data}"; AGENT_USER="{AGENT}"',
                      *(sh_func(SRC, n) for n in ("part_owner", "part_run", "part_read", "yaml_get", "yaml_get_in")),
                      *lines])


@pytest.mark.parametrize("rel", ["etc/agent/network.yaml", "data/update-ok"])
def test_a_fifo_on_the_place_of_an_agent_file_is_not_opened(tmp_path, rel):
    """Чтение не повисает (предел прогона — не ожидание): FIFO — не обычный файл."""
    prog = _reader(tmp_path,
                   'yaml_get "$AGENT_CONF/network.yaml" ssh_port; yaml_get_in "$AGENT_CONF/network.yaml" awg interface',
                   'part_read "$DATA_DIR/update-ok" | awk "NR == 1 { print \\$1 }" || true', "echo DONE")
    os.mkfifo(tmp_path / rel)
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    r = _bash(prog, bin_dir)
    assert r.returncode == 0 and r.stdout == "DONE\n", r.stdout + r.stderr


def test_an_agent_file_is_read_by_the_agent_with_a_limit_and_an_outside_file_by_root(tmp_path):
    bin_dir = tmp_path / "bin"; log = tmp_path / "calls.log"
    _agent_here(bin_dir, log)
    other = tmp_path / "other.yaml"; other.write_text("repo: DUMMY/other\n", encoding="utf-8")
    prog = _reader(tmp_path, 'yaml_get "$AGENT_CONF/updates.yaml" repo; echo',
                   'part_read "$DATA_DIR/update-ok"', f'yaml_get "{other}" repo; echo')
    (tmp_path / "etc" / "agent" / "updates.yaml").write_text("repo: DUMMY/agent  # x\n", encoding="utf-8")
    (tmp_path / "data" / "update-ok").write_text("5.0.0 1700000000\n", encoding="utf-8")
    r = _bash(prog, bin_dir)
    assert r.returncode == 0 and r.stdout == "DUMMY/agent\n5.0.0 1700000000\nDUMMY/other\n", r.stdout + r.stderr
    assert _calls(log) == [f"runuser -u {AGENT} -- timeout 5"] * 2, _calls(log)


def test_the_database_of_the_agent_is_opened_by_the_agent(tmp_path):
    bin_dir = tmp_path / "bin"; log = tmp_path / "calls.log"
    _agent_here(bin_dir, log)
    data = tmp_path / "data"; data.mkdir()
    con = sqlite3.connect(data / "bot.db"); con.execute("CREATE TABLE t (x)"); con.execute("PRAGMA user_version = 7")
    con.commit(); con.close()
    prog = "\n".join(["set -euo pipefail", f'DATA_DIR="{data}"; INSTALL_DIR="{tmp_path / "none"}"; AGENT_USER="{AGENT}"',
                      *(sh_func(SRC, n) for n in ("part_owner", "part_run", "db_schema_read")),
                      'DB_SCHEMA=0; DB_SCHEMA_WHY=""; DB_TABLES=0', 'db_schema_read; echo "$DB_SCHEMA $DB_TABLES"'])
    r = _bash(prog, bin_dir)
    assert r.returncode == 0 and r.stdout == "7 1\n", r.stdout + r.stderr
    assert _calls(log) == [f"runuser -u {AGENT} -- timeout 10"], _calls(log)


def test_the_join_check_of_a_gateway_runs_as_the_agent(tmp_path):
    bin_dir = tmp_path / "bin"; log = tmp_path / "calls.log"
    _agent_here(bin_dir, log)
    inst = tmp_path / "opt"; (inst / "venv" / "bin").mkdir(parents=True)
    py = inst / "venv" / "bin" / "python"
    py.write_text('#!/bin/sh\necho "py $* $AWG_BOT_DATA_DIR"\nexit 1\n', encoding="utf-8"); py.chmod(0o755)
    prog = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{inst}"; ETC_DIR="{tmp_path}/etc"; DATA_DIR="{tmp_path}/data"',
                      f'AGENT_USER="{AGENT}"', *(sh_func(SRC, n) for n in ("part_owner", "part_run", "agent_tool")),
                      'rc=0; agent_tool tools.gwjoined || rc=$?; echo "rc=$rc"'])
    r = _bash(prog, bin_dir)
    assert r.returncode == 0 and r.stdout == f"py -m tools.gwjoined {tmp_path}/data\nrc=1\n", r.stdout + r.stderr
    assert _calls(log) == [f"runuser -u {AGENT} -- timeout 30"], _calls(log)
    assert "agent_tool tools.gwjoined" in SRC and "bot_tool tools.gwjoined" not in SRC
    assert not re.findall(r"\bprev_code_py -c", SRC), "Python прежнего кода над файлами агента — от root"


# ── порт sshd при возврате прежней версии ────────────────────────────────────

def test_the_returned_port_is_read_and_written_by_the_agent(tmp_path):
    """Порт sshd сменили после обновления: прежний код читает и пишет network.yaml от пользователя агента —
    файл остаётся его (запись root оставила бы его root 0600, и агент его не прочёл бы)."""
    host = _Net(tmp_path, port=22).updated()
    host.live()
    host.sshd_listens(2222)
    log = tmp_path / "runuser.log"
    _agent_here(host.bin, log)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "  ssh_port: 2222\n" in host.app.read_text(encoding="utf-8")
    calls = _calls(log)
    assert f"runuser-put {AGENT}" in calls, calls
    assert calls and all(c.split()[2] == AGENT for c in calls if c.startswith("runuser ")), calls
