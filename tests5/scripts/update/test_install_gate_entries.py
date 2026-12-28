"""Вход установки у reconfigure, uninstall и сноса внешним установщиком (awg-bot.sh `install_gate`,
`cmd_install_gate`, `cmd_reconfigure`, `cmd_uninstall`).

Замок установки и отметка update-running держат только изменения на хосте: вопрос человеку — до входа
(`uninstall`) или после отпуска (мастер повторной перенастройки сервера); шаг токена `reconfigure --bot` хоста не
меняет и входа не проходит. Сторож взведён — отказ со сроком окна из настроек, от взвода не зависящим; таймера
нет — другие слова. `__install_gate` — тот же вход для сноса внешним установщиком: 0 — свободно и замок отпущен,
75 — занято, причина на экране.

`flock` и замок заданий — подставные из test_jobs_lock_probe.py (`_Lock`): взятие замка установки на fd 9
пишется отдельно от пробы замка заданий.

Цена ошибки: забытый на вопросе терминал запирал задания службы хоста, фиксацию и откат набора; шаг токена
отказывал при занятом замке, ничего на хосте не меняя; срок сторожа считался третьим способом и расходился с
таймером.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from tests5.kit.shell import etc_globals, put_core_env, sh_func
from tests5.scripts._parts import CLI, _func, _Host
from tests5.scripts.update.test_jobs_lock_probe import AT, GATE, SRC, _bash, _Lock

pytestmark = pytest.mark.unit

GUARD = ("yaml_get", "update_guard_window", "guard_get", "minutes_ru", "update_guard_timer_active", "install_gate")
# глобальные, которые функции сторожа берут из верха install/lib/updguard.sh; файл настроек — без пользователя части
GLOBALS = ("UPDATE_GUARD_UNIT=awg-bot-update-guard; UPDATE_GUARD_UNIT_AGAIN=awg-bot-update-guard-again; "
           "UPDATE_GUARD_MIN_DEF=10; UPDATE_GUARD_BOOT_MIN_DEF=5; part_read() { cat \"$1\"; }")
BUSY = {"update": {"lock_rc": 1}, "guard": {"guard": True}, "job": {"jobs_rc": 1}}


def _guard(lk: _Lock, at_ago: int | None = 120) -> None:
    at = f"AT={int(time.time()) - at_ago}\n" if at_ago is not None else ""
    (lk.state / "update-guard").write_text(f"VERSION=5.0.1\nPREV=5.0.0\n{at}", encoding="utf-8")


# ── reconfigure ───────────────────────────────────────────────────────────────

def _reconf(tmp: Path, *args: str, jobs_rc: int = 0, lock_rc: int = 0, guard: bool = False, pre: str = ""):
    lk = _Lock(tmp, jobs_rc=jobs_rc, lock_rc=lock_rc)
    inst = tmp / "opt"
    (inst / "awgbot").mkdir(parents=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    py = inst / "venv" / "bin" / "python"; py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8"); py.chmod(0o755)
    (inst / ".venvs" / "venv-5.0.0").mkdir(parents=True)
    (inst / ".venvs" / ".prev").write_text("venv-5.0.0\n", encoding="utf-8")
    put_core_env(tmp / "etc", "server")
    (tmp / "etc" / "core" / "bot.env").write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")   # установка доведена
    if guard:
        _guard(lk)
    log = tmp / "steps.log"
    logged = ("ensure_fw_tools", "ensure_time_sync", "parts_users", "parts_dirs", "seed_conf", "core_env_seed", "configure_topology", "agent_up",
              "systemctl", "bot_step", "tty_here")
    prog = "\n".join([
        "set -euo pipefail", f'STEPS="{log}"', AT, GLOBALS,
        f'INSTALL_DIR="{inst}"; {etc_globals(tmp, etc=tmp / "etc")}',
        f'DATA_DIR="{tmp / "data"}"; SERVICE=awg-bot; CORE_SERVICE=awg-core; GW_JOIN=""; CORE_ENV_CHANGED=0; ADVANCED=0',
        'die() { echo "DIE $*" >&2; exit 1; }; ok() { :; }; warn() { :; }; log() { :; }; require_root() { :; }',
        *(f'{n}() {{ _at {n}; }}' for n in logged), pre,
        *(sh_func(SRC, n) for n in (*GATE, *GUARD, "core_get", "install_role", "is_gateway_role",
                                     "require_installed", "cmd_reconfigure")),
        "UPDATE_LOCK_MINE=0", "cmd_reconfigure " + " ".join(args)])
    r = _bash(prog, lk.env)
    return r, lk, (log.read_text(encoding="utf-8").splitlines() if log.exists() else []), inst


def test_a_reconfigure_lets_the_lock_go_before_the_question_and_the_agent(tmp_path):
    r, lk, steps, _ = _reconf(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "core_env_seed fd9=open mark=yes" in steps, steps
    assert "configure_topology fd9=closed mark=no" in steps, "мастер спрашивает человека под замком"
    assert steps[-1] == "agent_up fd9=closed mark=no", steps
    assert not lk.mark.exists()


@pytest.mark.parametrize("pre", ["core_env_seed() { _at core_env_seed; CORE_ENV_CHANGED=1; }",
                                 "parts_users() { _at parts_users; PARTS_AGENT_MADE=1; }"], ids=["env", "agent_user"])
def test_the_host_service_is_restarted_under_the_lock_before_the_question(tmp_path, pre):
    r, _, steps, _ = _reconf(tmp_path, pre=pre)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "systemctl fd9=open mark=yes" in steps, steps
    assert "configure_topology fd9=closed mark=no" in steps, steps
    assert steps.index("systemctl fd9=open mark=yes") < steps.index("configure_topology fd9=closed mark=no"), steps


def test_the_token_step_runs_without_the_lock(tmp_path):
    r, lk, steps, _ = _reconf(tmp_path, "--bot")
    assert r.returncode == 0, r.stdout + r.stderr
    assert steps[-1] == "bot_step fd9=closed mark=no", steps


@pytest.mark.parametrize("busy", list(BUSY))
def test_the_token_step_passes_no_gate_whatever_holds_the_host(tmp_path, busy):
    r, lk, steps, _ = _reconf(tmp_path, "--bot", **BUSY[busy])
    assert r.returncode == 0, r.stdout + r.stderr
    assert steps[-1] == "bot_step fd9=closed mark=no", steps
    assert lk.takes() == [] and lk.probes() == [], "шаг токена прошёл вход установки"
    assert not lk.mark.exists()


@pytest.mark.parametrize("busy", ["update", "job"])
def test_a_reconfigure_under_a_busy_lock_is_refused_before_any_step(tmp_path, busy):
    r, lk, steps, _ = _reconf(tmp_path, **BUSY[busy])
    assert r.returncode == 1 and steps == [], r.stdout + r.stderr + str(steps)
    assert not lk.mark.exists()


def test_a_reconfigure_under_the_guard_is_refused_and_the_old_env_stays(tmp_path):
    r, lk, steps, inst = _reconf(tmp_path, guard=True)
    assert r.returncode == 1, r.stdout + r.stderr
    assert not [s for s in steps if not s.startswith("systemctl ")], steps   # systemctl — только вопрос о таймере
    assert (inst / ".venvs" / ".prev").read_text(encoding="utf-8") == "venv-5.0.0\n"
    assert (inst / ".venvs" / "venv-5.0.0").is_dir()
    assert not lk.mark.exists() and lk.probes() == []


def test_every_agent_step_of_a_reconfigure_follows_the_unlock():
    lines = [line.strip() for line in _func(CLI, "cmd_reconfigure").splitlines()]
    bot_at = lines.index('if [[ "$bot_only" -eq 1 ]]; then')
    bot_end = lines.index("return", bot_at)
    assert not any(line.startswith(("install_gate", "update_unlock", "update_lock")) for line in lines[bot_at:bot_end])
    gates = [i for i, line in enumerate(lines) if "install_gate" in line and not line.startswith("#")]
    assert [lines[i] for i in gates] == ['[[ "$bot_only" -eq 1 ]] || install_gate'], gates
    calls = [i for i, line in enumerate(lines)
             if line.startswith(("agent_up", "bot_step ||", "server_tail")) and not bot_at < i < bot_end]
    assert len(calls) == 5, calls
    lock_steps = ("update_unlock", "update_lock", "install_gate", '[[ "$bot_only" -eq 1 ]] || install_gate')
    for i in calls:
        # шаг, зовущий агента (и хвост установки: агент, токен), идёт после отпуска замка своей ветки
        last = max(j for j in range(i) if lines[j].startswith(lock_steps))
        assert lines[last] == "update_unlock", lines[i]
    tail = [line.strip() for line in _func(CLI, "server_tail").splitlines()]
    assert not any(line.startswith(("update_lock", "install_gate")) for line in tail), tail
    # запуск службы хоста установкой — под замком: раньше отпуска в своей ветке
    ups = [i for i, line in enumerate(lines) if line.split()[:1] == ["core_first_up"]]
    assert len(ups) == 2, ups
    for i in ups:
        unlock = next(j for j in range(i + 1, len(lines)) if lines[j] == "update_unlock")
        assert not any(line.startswith(("agent_up", "server_tail", "configure_topology")) for line in lines[i:unlock]), \
            lines[i:unlock + 1]
    assert gates[0] < bot_at < min(calls)
    # мастер повторной ветки сервера — сразу после отпуска; перезапуск службы хоста — раньше отпуска
    master = max(i for i, line in enumerate(lines) if line.split()[:1] == ["configure_topology"])
    restart = max(i for i, line in enumerate(lines[:master]) if line.startswith("systemctl try-restart"))
    assert lines[master - 1] == "update_unlock" and restart < master - 1, lines[restart:master + 1]


# ── сторож: срок — окно из настроек ───────────────────────────────────────────

def _minutes(n: int) -> str:
    return _bash("\n".join([sh_func(SRC, "minutes_ru"), f"minutes_ru {n}"]), {"PATH": "/usr/bin:/bin"}).stdout


def _guard_says(tmp: Path, *, at_ago: int | None, timer: bool):
    tmp.mkdir()
    lk = _Lock(tmp)
    _guard(lk, at_ago)
    (tmp / "agent").mkdir()
    (tmp / "agent" / "updates.yaml").write_text("guard_minutes: 7\n", encoding="utf-8")
    prog = "\n".join(["set -euo pipefail", 'die() { echo "$*" >&2; exit 1; }', "warn() { :; }", GLOBALS,
                      f'AGENT_CONF="{tmp / "agent"}"', f"systemctl() {{ return {0 if timer else 3}; }}",
                      *(sh_func(SRC, n) for n in (*GATE, *GUARD)), "UPDATE_LOCK_MINE=0", "install_gate"])
    r = _bash(prog, lk.env)
    assert r.returncode == 1 and not lk.mark.exists() and lk.probes() == [], r.stdout + r.stderr
    return r.stderr


def test_the_guard_is_said_to_decide_within_its_window_from_the_settings(tmp_path):
    said = {_guard_says(tmp_path / str(i), at_ago=ago, timer=True) for i, ago in enumerate((0, 120, 3600, None))}
    assert len(said) == 1, f"срок зависит от взвода: {said}"
    assert _minutes(7) in said.pop()


def test_a_guard_without_its_timer_is_said_otherwise(tmp_path):
    armed = _guard_says(tmp_path / "armed", at_ago=120, timer=True)
    bare = _guard_says(tmp_path / "bare", at_ago=120, timer=False)
    assert bare.strip() and bare != armed and _minutes(7) not in bare, bare


# ── uninstall: вопрос — до входа ──────────────────────────────────────────────

def _uninstall(tmp: Path, *, yes: bool = False, jobs_rc: int = 0, lock_rc: int = 0, guard: bool = False):
    h = _Host(tmp)
    lk = _Lock(tmp, jobs_rc=jobs_rc, lock_rc=lock_rc)
    if guard:
        _guard(lk)
    steps = tmp / "steps.log"
    prog = "\n".join(["set -uo pipefail", h.stubs(), f'STEPS="{steps}"', AT, GLOBALS,
                      'die() { echo "DIE $*" >&2; exit 1; }', "require_root() { :; }",
                      f'confirm() {{ _at confirm; _j confirm; return {0 if yes else 1}; }}', f'AGENT_CONF="{tmp}/agent"',
                      *(sh_func(SRC, n) for n in (*GATE, *GUARD)), "UPDATE_LOCK_MINE=0", "prev_data_gone() { :; }",
                      _func(CLI, "cmd_uninstall"), "cmd_uninstall"])
    r = _bash(prog, lk.env)
    # вопрос о таймере сторожа — чтение, не изменение; rm — подставной журнал обвязки
    calls = [c for c in h.calls() if not c.startswith(("rm ", "systemctl is-active"))]
    return r, lk, calls, (steps.read_text(encoding="utf-8").splitlines() if steps.exists() else [])


def test_an_uninstall_asks_before_the_lock_and_a_no_takes_nothing(tmp_path):
    r, lk, calls, steps = _uninstall(tmp_path)
    assert r.returncode == 0 and calls == ["confirm"], r.stdout + r.stderr + str(calls)
    assert steps == ["confirm fd9=closed mark=no"], steps
    assert lk.takes() == [] and lk.probes() == []


@pytest.mark.parametrize("busy", list(BUSY))
def test_a_yes_on_a_busy_host_is_refused_before_any_unit_is_touched(tmp_path, busy):
    r, lk, calls, steps = _uninstall(tmp_path, yes=True, **BUSY[busy])
    assert r.returncode == 1 and calls == ["confirm"], r.stdout + r.stderr + str(calls)
    assert steps == ["confirm fd9=closed mark=no"] and lk.takes(), steps


# ── __install_gate: вход сноса внешним установщиком ───────────────────────────

def _gate(tmp: Path, **kw):
    lk = _Lock(tmp, jobs_rc=kw.get("jobs_rc", 0), lock_rc=kw.get("lock_rc", 0))
    if kw.get("guard"):
        _guard(lk)
    prog = "\n".join(["set -euo pipefail", 'die() { echo "DIE $*" >&2; exit 1; }', "require_root() { :; }",
                      "warn() { :; }", GLOBALS, f'AGENT_CONF="{tmp}/agent"', "systemctl() { return 0; }",
                      *(sh_func(SRC, n) for n in (*GATE, *GUARD, "cmd_install_gate")), "UPDATE_LOCK_MINE=0",
                      "cmd_install_gate", "echo after"])
    return _bash(prog, lk.env), lk


def test_the_gate_on_a_free_host_answers_zero_and_lets_the_lock_go(tmp_path):
    r, lk = _gate(tmp_path)
    assert r.returncode == 0 and r.stdout.strip() == "after", r.stdout + r.stderr
    assert lk.takes() and len(lk.probes()) == 1 and not lk.mark.exists()


@pytest.mark.parametrize("busy", list(BUSY))
def test_the_gate_on_a_busy_host_answers_75_with_the_reason(tmp_path, busy):
    r, lk = _gate(tmp_path, **BUSY[busy])
    assert r.returncode == 75 and "after" not in r.stdout, r.stdout + r.stderr
    assert len(r.stderr.strip().splitlines()) == 1, r.stderr
    assert not lk.mark.exists()


def test_the_gate_is_a_verb_of_the_script():
    assert re.search(r"^\s*__install_gate\)\s+cmd_install_gate\s*;;", CLI, re.M)
