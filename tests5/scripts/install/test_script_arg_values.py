"""Ключи без значений и путь уборки поставки: `--role` без значения, `--cleanup` без двух значений
(awg-bot.sh reconfigure, установщик) — отказ словом и кодом ≠ 0; уборка каталога распаковки не идёт
по пути с «..».

Цена ошибки: `shift N` под set -e выходил кодом 1 без единого слова — человек не узнаёт, что не так;
«/tmp/../<что угодно>» проходил шаблон временного каталога и уходил под `rm -rf`.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests5.scripts._parts import CLI, INSTALLER, _func

pytestmark = pytest.mark.unit

_DIE = 'die() { echo "DIE $*" >&2; exit 1; }\n'


def _bash(prog: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", prog, "t", *args], capture_output=True, text=True, timeout=20,
                          env={"PATH": "/usr/bin:/bin"})


@pytest.mark.parametrize("argv", [["--role"], ["--cleanup"], ["--cleanup", "/tmp/awg-bot-install.x"]],
                         ids=["role", "cleanup-none", "cleanup-one"])
def test_reconfigure_refuses_a_key_without_its_values_in_words(argv):
    prog = "set -euo pipefail\n" + _DIE + _func(CLI, "cmd_reconfigure") + '\ncmd_reconfigure "$@"\n'
    r = _bash(prog, *argv)
    assert r.returncode != 0 and f"DIE reconfigure {argv[0]}:" in r.stderr, (r.returncode, r.stderr)


def test_the_installer_refuses_a_role_without_a_value_in_words():
    frag = INSTALLER[INSTALLER.index('ROLE="${AWG_BOT_ROLE:-server}"'):INSTALLER.index("PASS_ARGS=()")]
    prog = "set -euo pipefail\n" + _DIE + 'JOIN_TOKEN=""; ASSUME_YES=0\n' + frag + 'echo "ROLE=$ROLE"\n'
    r = _bash(prog, "--role")
    assert r.returncode != 0 and "DIE --role:" in r.stderr, (r.returncode, r.stderr)
    r = _bash(prog, "--role", "gateway")
    assert r.returncode == 0 and "ROLE=gateway" in r.stdout, r.stderr



def _role_parse(*args: str, env_role: str | None = None) -> subprocess.CompletedProcess:
    """Разбор ключей установщика и всё, что идёт за ним до первого шага: отказ после конца разбора уже поздно —
    дальше роль сравнивают только со словом gateway, и опечатка шла по ветке сервера."""
    frag = INSTALLER[INSTALLER.index('ROLE="${AWG_BOT_ROLE:-server}"'):INSTALLER.index("PASS_ARGS=()")]
    prog = "set -euo pipefail\n" + _DIE + 'JOIN_TOKEN=""; ASSUME_YES=0\n' + frag + 'echo "ROLE=$ROLE"\n'
    env = {"PATH": "/usr/bin:/bin", **({"AWG_BOT_ROLE": env_role} if env_role is not None else {})}
    return subprocess.run(["bash", "-c", prog, "t", *args], capture_output=True, text=True, timeout=20, env=env)


@pytest.mark.parametrize("args, env_role", [(("--role", "gw"), None), ((), "gatway"), ((), "Gateway"),
                                            (("--role", "server "), None)],
                         ids=["key-gw", "env-typo", "env-case", "key-space"])
def test_a_role_outside_the_two_words_is_refused_at_parsing(args, env_role):
    """`--role gw` проходил защиту «шлюз без команды подключения — отказ до сноса», пункт 2 меню сносил установку
    шлюза, а `reconfigure --first-run --role gw` отказывал уже потом — хост без агента."""
    r = _role_parse(*args, env_role=env_role)
    assert r.returncode != 0 and "DIE --role:" in r.stderr, (r.returncode, r.stdout, r.stderr)
    assert "ROLE=" not in r.stdout, "после неверной роли установщик пошёл дальше"


@pytest.mark.parametrize("args, env_role, want", [((), None, "server"), (("--role", "gateway"), None, "gateway"),
                                                  ((), "gateway", "gateway"), (("--role", "server"), "gateway", "server")])
def test_the_two_role_words_and_the_default_pass(args, env_role, want):
    r = _role_parse(*args, env_role=env_role)
    assert r.returncode == 0 and f"ROLE={want}" in r.stdout, (r.returncode, r.stdout, r.stderr)

def _dotted_tmp_path(target: Path) -> str:
    """Путь к `target`, который начинается с /tmp/ и проходит через «..»."""
    real = os.path.realpath(target)
    tmp = os.path.realpath("/tmp")
    rel = os.path.relpath(real, tmp)
    path = "/tmp/" + rel if rel.startswith("..") else f"/tmp/../{os.path.basename(tmp)}/{rel}"
    assert ".." in path.split("/") and os.path.realpath(path) == real, path
    return path


def test_the_delivery_cleanup_does_not_follow_a_path_with_dot_dot(tmp_path):
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep").write_text("DUMMY\n", encoding="utf-8")
    prog = 'log() { echo "LOG $*"; }\n' + _func(CLI, "cleanup_delivery") + '\ncleanup_delivery "$1" ""\n'
    r = _bash(prog, _dotted_tmp_path(victim))
    assert r.returncode == 0, r.stderr
    assert (victim / "keep").is_file(), "путь с «..» ушёл под rm -rf"


def test_a_path_ending_in_dot_dot_is_left_with_a_line_and_never_removed(tmp_path):
    """`/tmp/<каталог>/..` — это сам /tmp: шаблон временного каталога пропустил бы его под `rm -rf`."""
    import shutil
    import tempfile
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "rm.log"
    (bin_dir / "rm").write_text(f'#!/bin/sh\necho "rm $*" >> "{journal}"\n', encoding="utf-8")
    (bin_dir / "rm").chmod(0o755)
    made = tempfile.mkdtemp(prefix="awg-bot-install.", dir="/tmp")
    try:
        path = f"/tmp/{os.path.basename(made)}/.."
        prog = 'log() { echo "LOG $*"; }\n' + _func(CLI, "cleanup_delivery") + '\ncleanup_delivery "$1" ""\n'
        r = subprocess.run(["bash", "-c", prog, "t", path], capture_output=True, text=True, timeout=20,
                           env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    finally:
        shutil.rmtree(made, ignore_errors=True)
    assert r.returncode == 0, r.stderr
    rm_calls = journal.read_text(encoding="utf-8").splitlines() if journal.exists() else []
    assert not [c for c in rm_calls if "-rf" in c.split()], rm_calls
    assert [ln for ln in r.stdout.splitlines() if ln.startswith("LOG ") and ln.endswith(path)], r.stdout
