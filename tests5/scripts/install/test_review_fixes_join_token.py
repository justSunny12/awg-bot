"""Токен подключения шлюза — по цепочке установщик → awg-bot.sh → агент
только окружением (AWG_JOIN_TOKEN), не в argv: argv виден в ps всем
пользователям хоста и попадает в журнал sudo.

Прогоняется настоящий кусок: разбор ключей установщика и передача их
установщику из поставки.

Цена ошибки: токен в списке процессов и в /var/log/auth.log — любой, кто его
прочёл в течение часа, держит линк слота на ключах токена.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.scripts.install import test_gateway_first_run as first_run
from tests5.scripts.install import test_installer_join as installer_join
from tests5.scripts.update import test_update_then_join as then_join

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
INSTALLER = ROOT / "install" / "awg-bot-install.sh"
BOT = ROOT / "awg-bot.sh"
TOKEN = "AWGJ1.DUMMYTOKENDUMMYTOKEN"


def _func(text: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


# ── установщик: разбор ключей и передача установщику из поставки ────────────

def _installer(tmp_path, *args: str, env_token: str = "") -> tuple[list[str], dict]:
    """Разбор ключей настоящего установщика, затем вложенный вызов с
    PASS_ARGS — как установщик из трубы зовёт установщик из поставки; тот
    пишет свой argv и AWG_JOIN_TOKEN."""
    src = INSTALLER.read_text(encoding="utf-8")
    frag = src[src.index('ROLE="${AWG_BOT_ROLE:-server}"'):src.index('if [[ -n "$JOIN_TOKEN" ]]; then\n    # ровно')]
    child = tmp_path / "child.sh"
    child.write_text('#!/usr/bin/env bash\nfor a in "$@"; do echo "ARG $a"; done\necho "TOK=${AWG_JOIN_TOKEN-}"\n',
                     encoding="utf-8")
    prog = ("set -euo pipefail\n"
            'die() { echo "DIE $*" >&2; exit 1; }\njoin_parse() { [[ "$1" == AWGJ1.* ]]; }\n'
            'join_bad() { die "плохой токен"; }\n'
            'JOIN_TOKEN=""; ASSUME_YES=0\n' + frag
            + 'echo "EXTRA ${EXTRA[*]}"\n'
            + f'bash "{child}" --skip-verify ${{PASS_ARGS[@]+"${{PASS_ARGS[@]}}"}}\n')
    env = {"PATH": "/usr/bin:/bin"}
    if env_token:
        env["AWG_JOIN_TOKEN"] = env_token
    r = subprocess.run(["bash", "-c", prog, "installer", *args], capture_output=True, text=True, timeout=20,
                       env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    return [ln[4:] for ln in lines if ln.startswith("ARG ")], {
        "tok": next(ln[4:] for ln in lines if ln.startswith("TOK=")),
        "extra": next(ln[6:] for ln in lines if ln.startswith("EXTRA ")).split()}


@pytest.mark.parametrize("how", ["argv", "env"])
def test_the_installer_hands_the_token_on_only_in_the_environment(tmp_path, how):
    args = ["--yes", "--join", TOKEN] if how == "argv" else ["--yes", "--join"]
    argv, out = _installer(tmp_path, *args, env_token=TOKEN if how == "env" else "")
    assert TOKEN not in " ".join(argv), f"токен во вложенном argv: {argv}"
    assert argv == ["--skip-verify", "--yes", "--join"], argv
    assert out["tok"] == TOKEN, "установщик из поставки токена не получил"
    assert out["extra"] == ["--join"], "reconfigure --first-run получит токен в argv"


# ── дальше по цепочке: первый прогон, повтор на стоящем агенте, обновление ──

def test_the_first_run_hands_the_token_to_the_join_only_in_the_environment(tmp_path):
    got = first_run.run(tmp_path, how="env")
    assert got.rc == 0 and got.tokens == [first_run.TOKEN], got.steps
    assert not [s for s in got.steps if first_run.TOKEN in s], got.steps


def test_a_token_in_the_argv_of_the_first_run_is_refused_before_any_step_and_not_repeated(tmp_path):
    """`--join <токен>` — значение argv больше не берётся: отказ формы раньше любого шага, и в его строке токена
    нет (он уже был в ps — повторять его в журнал незачем)."""
    got = first_run.run(tmp_path, how="argv")
    assert got.rc == 1 and got.die(), got.steps
    assert got.names() == [] and got.tokens == [], got.steps
    assert not [s for s in got.steps if first_run.TOKEN in s], got.steps


@pytest.mark.parametrize("have", ["3.4.0", "3.3.1"], ids=["same-release", "other-release"])
def test_the_installer_hands_the_token_to_the_verb_and_the_update_only_in_the_environment(tmp_path, have):
    """Глаголу подключения токен — в AWG_JOIN_TOKEN; обновлению — только в AWG_UPDATE_THEN_JOIN (нужен ему
    в конце): вторая копия в окружении досталась бы pip, apt и сборке ядра."""
    r, calls = installer_join._existing(tmp_path, have, "3.4.0", "y")
    assert r.returncode == 0 and len(calls) == 2, (r.stderr, calls)
    for c in calls:
        argv = c.split(" JOIN=", 1)[0]
        assert "AWGJ1.DUMMY" not in argv, c
        if c.startswith("awg-bot __update "):
            assert c.endswith(" JOIN=AWGJ1.DUMMY TOK="), c
        else:
            assert c.endswith(" TOK=AWGJ1.DUMMY"), c


def test_the_update_hands_the_token_to_the_verb_only_in_the_environment(tmp_path):
    r, calls = then_join._run(tmp_path, then_join.TOKEN)
    assert r.returncode == 0
    assert [c for c in calls if c.startswith("ARG ")] == ["ARG __join"], calls
