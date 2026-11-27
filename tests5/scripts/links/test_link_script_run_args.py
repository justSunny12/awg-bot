"""install/routing-link-setup.sh: помощник `run` исполняет программу с аргументами,
а не строку.

Скрипт зовут служба хоста, юнит `awg-link@` при загрузке и человек — от root.
Значения из окружения и настроек идут в команды `run`; прежде `run` склеивал их в
строку и отдавал `sh -c`, и любой «;», `$(…)` или пробел, пропущенный проверкой
формы, становился командой. Теперь значение — один аргумент программы. Что
сохраняется от прежнего `run`: строка `  $ …` в выводе (её читает человек и
журнал службы хоста), код отказа команды (под `set -e` он останавливает режим:
`--down` и `--reassert` из юнита отдают его systemd), а у команд, чей отказ прежде
проглатывала строка `… 2>/dev/null || true` (`run_quiet`), — тишина в stderr и
продолжение режима: снятие линка, у которого юнита или интерфейса уже нет, обязано
дойти до удаления ключей.

Цена ошибки: вернись строка через оболочку — команда от root из значения; потеряй
`run_quiet` проглатывание — `--rollback` на уже погашенном линке обрывается до
`rm` и оставляет на сервере ключи снятого шлюза, а `--join-stage` при замене
устройства не ставит линк на ключи токена; проглоти `run` отказ — `awg-link@`
«поднят», а линка нет.

Части `run`/`run_quiet` гоняются фрагментом под sh, режимы — всем скриптом под
подставными программами (tests5/kit/shkit.py).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import SH, fake_cmd
from tests5.kit.shcases.link import CONF, GW, LIVE, STAGED, S
from tests5.kit.shkit import Case, rule, run_case

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[3] / "install" / S
TEXT = SCRIPT.read_text(encoding="utf-8")


def _body(name: str) -> str:
    m = re.search(rf"^{name}\(\)\s*\{{\n(.*?)^\}}\n", TEXT, re.M | re.S)
    assert m, f"в скрипте нет помощника {name}"
    return m.group(0)


# ── текст скрипта ────────────────────────────────────────────────────────────

def test_helpers_run_the_arguments_not_a_string():
    for name in ("run", "run_quiet"):
        body = _body(name)
        assert not re.search(r"\b(sh|bash)\s+-c\b|\beval\b", body), f"{name} снова разбирает строку оболочкой:\n{body}"
        assert '"$@"' in body, f"{name} не исполняет свои аргументы:\n{body}"


def test_no_call_passes_a_whole_command_as_one_string():
    calls = re.findall(r'(?<![\w-])run(?:_quiet)?\s+(\S.*)', TEXT)
    assert len(calls) >= 18, "вызовов run подозрительно мало — разбор сломался"
    single = [c for c in calls if re.match(r'"[^"]*\s', c)]
    assert single == [], f"команда строкой в одном аргументе: {single}"


# ── помощники фрагментом ─────────────────────────────────────────────────────

def _fragment(tmp: Path, body: str, mode: str = "apply") -> subprocess.CompletedProcess:
    bin_ = tmp / "bin"
    bin_.mkdir(exist_ok=True)
    fake_cmd(bin_ / "argv", f'for a in "$@"; do printf "[%s]\\n" "$a"; done >> {tmp}/argv.log\nexit 0\n')
    fake_cmd(bin_ / "fails", 'echo "fails: boom" >&2\nexit 3\n')
    script = f"set -e\nMODE={mode}\n{_body('run')}{_body('run_quiet')}\n{body}\n"
    return subprocess.run([SH, "-c", script], capture_output=True, text=True, cwd=tmp,
                          env={"PATH": f"{bin_}:/usr/bin:/bin"})


def test_an_argument_reaches_the_program_whole_and_is_not_run(tmp_path):
    r = _fragment(tmp_path, "run argv 'a b' '$(touch pwn)' ';touch pwn2' '*'")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "argv.log").read_text(encoding="utf-8").splitlines() == \
        ["[a b]", "[$(touch pwn)]", "[;touch pwn2]", "[*]"]
    assert not list(tmp_path.glob("pwn*")), "значение исполнилось командой"
    assert r.stdout == "  $ argv a b $(touch pwn) ;touch pwn2 *\n"


def test_a_failed_command_stops_the_mode_with_its_code(tmp_path):
    r = _fragment(tmp_path, "run fails\necho after")
    assert r.returncode == 3
    assert "after" not in r.stdout
    assert r.stdout == "  $ fails\n"
    assert "boom" in r.stderr, "stderr команды run не прячет"


def test_quiet_swallows_the_failure_and_its_stderr_and_prints_the_same_line(tmp_path):
    r = _fragment(tmp_path, "run_quiet fails x\necho after")
    assert r.returncode == 0
    assert r.stdout == "  $ fails x 2>/dev/null || true\nafter\n"
    assert r.stderr == ""


def test_quiet_keeps_the_arguments_whole(tmp_path):
    r = _fragment(tmp_path, "run_quiet argv 'a b' '$(touch pwn)'")
    assert r.returncode == 0
    assert (tmp_path / "argv.log").read_text(encoding="utf-8").splitlines() == ["[a b]", "[$(touch pwn)]"]
    assert not list(tmp_path.glob("pwn*"))


@pytest.mark.parametrize("helper", ["run", "run_quiet"])
def test_plan_mode_only_shows_the_command(tmp_path, helper):
    r = _fragment(tmp_path, f"{helper} argv x", mode="plan")
    assert r.returncode == 0
    assert r.stdout.startswith("  would: argv x")
    assert not (tmp_path / "argv.log").exists()


# ── режимы целиком: отказы команд ────────────────────────────────────────────

def _cmds(snap: dict) -> list[str]:
    return [c["cmd"] for c in snap["calls"]]


def test_rollback_goes_on_past_a_unit_and_link_that_are_already_gone(tmp_path):
    case = Case(S, "rollback.gone", ("--rollback",), seed=STAGED,
                rules=(rule("systemctl disable*", rc=1, err="Failed to disable unit\n"),
                       rule("awg-quick down awglink", rc=1, err="is not a WireGuard interface\n")))
    snap = run_case(case, tmp_path)
    assert snap["rc"] == 0, snap
    assert not any("Failed" in s or "WireGuard" in s for s in snap["stderr"]), snap["stderr"]
    gone = set(snap["gone"])
    assert {f"<R>{CONF}", f"<R>{GW}", f"<R>{CONF}.next", f"<R>{GW}.next"} <= gone, "ключи снятого линка остались"
    cmds = _cmds(snap)
    assert cmds.index("awg-quick down awglink") < cmds.index("systemctl daemon-reload")


def test_join_stage_replaces_a_link_whose_interface_is_already_down(tmp_path):
    case = Case(S, "join-stage.down-fails", ("--join-stage",),
                env={"ENDPOINT_HOST": "203.0.113.10", "JOIN_ID": "0123456789abcdef", "JOIN_PREV": "1",
                     "CLIENT_SUBNET": "10.8.1.0/24"},
                seed=LIVE, rules=(rule("awg-quick down awglink", rc=1, err="not up\n"),))
    snap = run_case(case, tmp_path)
    assert snap["rc"] == 0, snap
    assert snap["stdout"][-2] == "join: staged"
    assert "awg-quick up awglink" in _cmds(snap)


def test_down_from_the_unit_reports_a_failed_awg_quick(tmp_path):
    case = Case(S, "down.fails", ("--down",), seed=LIVE, links=("awglink",),
                rules=(rule("awg-quick down awglink", rc=1, err="busy\n"),))
    snap = run_case(case, tmp_path)
    assert snap["rc"] == 1


def test_reassert_from_the_unit_fails_when_the_link_does_not_come_up(tmp_path):
    case = Case(S, "reassert.up-fails", ("--reassert",), seed=LIVE,
                rules=(rule("awg-quick up awglink", rc=1, err="Invalid argument\n"),))
    snap = run_case(case, tmp_path)
    assert snap["rc"] == 1
    assert not any(c.startswith("iptables") for c in _cmds(snap)), "после отказа подъёма режим пошёл дальше"
