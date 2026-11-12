"""routing-host-setup.sh исполняет команды по аргументам, а не строкой.

Скрипт работает от root, а значения в его командах приходят из настроек и
окружения. Пока `run` отдавал строку оболочке (`sh -c "$*"`), значение с «;»,
`$(…)` или пробелом становилось командой; форма значений проверяется до
действий, но это вторая линия. Теперь программа получает аргументы как есть.
Печать строки `  $ …` прежняя — её читает человек и держат эталоны вызовов
(tests/unit/test_shsnap.py).

Помощники гоняются настоящим кодом скрипта (вырезкой) с подставной программой,
которая пишет свои аргументы построчно.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from tests.conftest import SH, fake_cmd

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "install" / "routing-host-setup.sh"
# программы, которые скрипт зовёт через run/run_quiet: новая — сначала сюда, с проверкой
# формы её аргументов в скрипте
PROGRAMS = {"iptables", "ip", "nft", "rm", "systemctl", "sysctl"}


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _body(text: str, name: str) -> str:
    m = re.search(rf"^{name}\(\) *\{{\n.*?^\}}$", text, re.S | re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


def test_the_helpers_hand_no_string_to_a_shell(script):
    for name in ("run", "run_quiet"):
        body = _body(script, name)
        assert '"$@"' in body, body
        assert "sh -c" not in body and "eval" not in body, body


def test_every_call_names_a_program_and_no_call_passes_a_command_string(script):
    calls = re.findall(r"^\s*run(?:_quiet)? +(\S+)", script, re.M)
    assert len(calls) == 22, calls
    assert set(calls) <= PROGRAMS, sorted(set(calls) - PROGRAMS)
    assert not re.search(r"""(?<![\w-])run(?:_quiet)? +["']""", script), "команда строкой"


def _helpers(script: str, tmp_path: Path, mode: str, tail: str) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "argv"
    fake_cmd(bin_dir / "argv", f'for a in "$@"; do printf "%s\\n" "$a" >> "{log}"; done\nexit 0\n')
    fake_cmd(bin_dir / "bad", 'echo "bad: refused" >&2\nexit 3\n')
    helpers = script[script.index("\nsay()  {") + 1:script.index("\n# Юнит обязан ссылаться")]
    (tmp_path / "matches-a-glob").write_text("", encoding="utf-8")
    prog = "\n".join(["set -e", f"MODE={mode}", helpers, tail])
    return subprocess.run([SH, "-c", prog], capture_output=True, text=True, timeout=10, cwd=tmp_path,
                          env={"PATH": f"{bin_dir}:/usr/bin:/bin"})


@pytest.mark.parametrize("mode", ["apply", "rollback"])
def test_an_argument_reaches_the_program_as_is(script, tmp_path, mode):
    """Пробел, «;», `$(…)` и шаблон имён файлов — одним аргументом, ничего не исполнено
    и не раскрыто; печать — те же слова через пробел, как прежде."""
    args = ["a b", f"$(touch {tmp_path}/pwn)", f"x;touch {tmp_path}/pwn2", "matches-*"]
    tail = "run argv " + " ".join(f"'{a}'" for a in args)
    r = _helpers(script, tmp_path, mode, tail)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout == "  $ argv " + " ".join(args) + "\n", r.stdout
    assert (tmp_path / "argv").read_text(encoding="utf-8").splitlines() == args
    assert not (tmp_path / "pwn").exists() and not (tmp_path / "pwn2").exists()


def test_a_failed_command_still_stops_the_script_with_its_code(script, tmp_path):
    r = _helpers(script, tmp_path, "apply", "run bad x\necho after")
    assert r.returncode == 3, r.stdout + r.stderr
    assert r.stdout == "  $ bad x\n", r.stdout
    assert "bad: refused" in r.stderr, "ошибку программы run не прячет"


@pytest.mark.parametrize("mode", ["apply", "rollback"])
def test_run_quiet_swallows_the_failure_and_its_errors_and_says_so(script, tmp_path, mode):
    """Прежняя строка `… 2>/dev/null || true`: отказ не роняет скрипт, ошибок не видно,
    печать называет хвост как прежде."""
    r = _helpers(script, tmp_path, mode, "run_quiet bad x\nrun_quiet argv 'a b'\necho after")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout == ("  $ bad x 2>/dev/null || true\n"
                        "  $ argv a b 2>/dev/null || true\n"
                        "after\n"), r.stdout
    assert r.stderr == "", r.stderr
    assert (tmp_path / "argv").read_text(encoding="utf-8").splitlines() == ["a b"]


def test_the_plan_prints_and_runs_nothing(script, tmp_path):
    r = _helpers(script, tmp_path, "plan", "run argv a 'b c'\nrun_quiet argv d\nrun bad x")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout == ("  would: argv a b c\n"
                        "  would: argv d 2>/dev/null || true\n"
                        "  would: bad x\n"), r.stdout
    assert not (tmp_path / "argv").exists(), "план исполнил команду"
