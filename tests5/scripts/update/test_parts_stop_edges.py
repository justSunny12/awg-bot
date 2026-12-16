"""Части в обновлении, откате и стороже: края останова и запуска (install/lib/parts.sh, update.sh, updpost.sh, updguard.sh, updhold.sh, rollback.sh).

Владельцы каталогов частей отдаются только из того, чем владеет root (жёсткая ссылка на чужой файл — нет), и
при возврате снимка — до шагов, которые пишет в возвращённые настройки пользователь агента. После останова
службы хоста части проверяются ещё раз (их могла поднять её операция) и считаются работающими и в
перезапуске после падения. Каталог под прежний код заводится до останова; ловушка первой половины над
неполным деревом части не поднимает; во второй половине роковой — только отказ запуска агента; пауза частей
из запуска службы хоста переживает его убийство; итог rollback — одной строкой; отказ отката набора
взводит сторожа заново; отказ простой команды rollback поднимает части.

Цена ошибки: агент, отданный во владение чужому файлу через ссылку, читает и правит его; части, оставленные
стоять после прерванного отката или отказа, — сервер без бота до перезагрузки; части над смесью двух версий;
откат из-за бота, у которого просто нет сети; сторож, снятый отказом отката набора, — новая версия без
проверки выхода на связь.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, etc_globals, fake_cmd, find_as_root, flat, parts_life, sh_func
from tests5.scripts.update.test_parts_lifecycle import _parts_owned
from tests5.scripts.update.test_rollback_host_state import _Net
from tests5.scripts.update.test_update_guard import _exe, _Host
from tests5.scripts.update.test_update_post_reboot import _hook, _line, _reboot_at
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_SERVICE")
BOT = core_value("SERVICE")
CORE = core_value("CORE_SERVICE")
AGENT_USER = core_value("AGENT_USER")
SRC = flat()


def _at(log: list[str], line: str) -> int:
    assert line in log, f"нет «{line}» в журнале: {log}"
    return log.index(line)


# ── владельцы ────────────────────────────────────────────────────────────────

def test_a_hard_link_to_a_root_file_in_a_part_folder_keeps_its_owner(tmp_path):
    conf = tmp_path / "etc" / "agent"; conf.mkdir(parents=True)
    (conf / "network.yaml").write_text("DUMMY\n", encoding="utf-8")
    outside = tmp_path / "shadow"; outside.write_text("DUMMY root secret\n", encoding="utf-8")
    os.link(outside, conf / "linked")
    (conf / "sym").symlink_to(outside)
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "calls.log"
    fake_cmd(bin_dir / "getent", f'[ "$2" = "{AGENT_USER}" ] && echo "$2:x:990:990::/nonexistent:/usr/sbin/nologin" && exit 0\nexit 2\n')
    fake_cmd(bin_dir / "chown", f'echo "chown $*" >> "{log}"\n')
    find_as_root(bin_dir)
    prog = "\n".join(["set -euo pipefail", etc_globals(tmp_path, etc=tmp_path / "etc"),
                      f'DATA_DIR="{tmp_path}/data"; BOT_DATA_DIR="{tmp_path}/ui"',
                      'warn() { echo "WARN $*" >&2; }; ok() { :; }; log() { :; }', parts_life(SRC), "parts_owners"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    given = [a for ln in log.read_text(encoding="utf-8").splitlines() for a in ln.split()[3:]]
    assert str(conf) in given and str(conf / "network.yaml") in given, given
    assert str(conf / "linked") not in given and str(conf / "sym") not in given, given
    assert str(conf / "linked") in r.stderr and "WARN" in r.stderr, r.stderr


def test_a_snapshot_from_a_host_without_part_users_is_owned_before_the_port_of_sshd_is_written(tmp_path):
    """Снимок снят, когда пользователей частей не было: пользователь агента пишет порт sshd в возвращённые
    настройки — они уже его."""
    host = _Net(tmp_path, port=22).updated()
    host.live()
    host.sshd_listens(2222)
    _parts_owned(host)
    conf = host.conf / "network.yaml"
    # пользователь агента не читает настроек, которые ему ещё не отданы
    _exe(host.bin / "runuser", '#!/bin/sh\nshift 2\n[ "$1" = -- ] && shift\n'
         f'case "$*" in *python*) grep -q "^chown -h {AGENT_USER}:{AGENT_USER} .*{conf}" "$CALLS" || exit 1 ;; esac\n'
         'exec "$@"\n')
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert "Files.put app.network.ssh_port 2222" in log, r.stdout + r.stderr
    assert "  ssh_port: 2222\n" in host.app.read_text(encoding="utf-8")


# ── останов: части стоят и после службы хоста ────────────────────────────────

def test_parts_raised_while_the_host_service_stops_are_stopped_again(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    body = (host.bin / "systemctl").read_text(encoding="utf-8")
    # операция службы хоста, начатая до её останова, поднимает бота, а с ним агента
    _exe(host.bin / "systemctl", body.replace(
        'd="$CALLS.down"\n', f'd="$CALLS.down"\n[ "$1 $2" = "stop {CORE}" ] && rm -f "$d.{AGENT}" "$d.{BOT}"\n', 1))
    r = host.guard()
    log = host.log()
    core = _at(log, f"systemctl stop {CORE}")
    again = [c for c in log[core:] if c in (f"systemctl stop {BOT}", f"systemctl stop {AGENT}")]
    assert again == [f"systemctl stop {BOT}", f"systemctl stop {AGENT}"], log
    assert "останавливаю снова" in r.stderr
    assert host.whose() == "old" and _at(log, f"systemctl start {AGENT}") > core


def test_a_part_waiting_for_its_restart_is_paused_too(tmp_path):
    """Упавший агент между попытками перезапуска — activating: откат из запуска службы хоста его останавливает."""
    host = _Host(tmp_path)
    host.post_update()
    host.guard("--start", run_rc=1, agent_rc=3, env={"ACT_STATE": "activating"})
    log = host.log()
    assert _at(log, f"systemctl stop {BOT}") < _at(log, f"systemctl stop {AGENT}") \
        < _at(log, f"systemctl start --no-block {AGENT}"), log


def test_the_second_half_after_a_reboot_with_running_parts_stops_them_before_the_return(tmp_path):
    host = _line(tmp_path)
    _reboot_at(host, "ensure_host_autostart")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard", "--start")
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert host.whose() == "old"
    assert _at(log, f"systemctl is-active --quiet {AGENT}") < _at(log, f"systemctl stop {BOT}") \
        < _at(log, f"systemctl stop {AGENT}") < _at(log, "systemctl disable awg-core.service") \
        < _at(log, f"systemctl start --no-block {AGENT}") < _at(log, f"systemctl start --no-block {BOT}"), log


# ── первая половина ──────────────────────────────────────────────────────────

def test_the_folder_for_the_old_code_is_made_before_the_parts_stop():
    body = sh_func(SRC, "cmd_update")
    assert body.index('mkdir -p "$UPDATE_PREV"') < body.index("rescue_arm update_rescue") < body.index("parts_stop")


def _rescue(tmp_path: Path, run_rc: int) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Ловушка первой половины по тексту: план лежит, исполнитель отвечает `run_rc` (2 — прежний код не встал)."""
    log = tmp_path / "calls.log"; log.write_text("", encoding="utf-8")
    journal = tmp_path / "prev-return"; journal.write_text("WHO=update\n", encoding="utf-8")
    stubs = {n: f'{n}() {{ echo {n} >> "{log}"; }}' for n in ("parts_start", "update_mark_clear", "update_work_drop")}
    stubs["prev_return_run"] = f'prev_return_run() {{ echo prev_return_run >> "{log}"; PR_RC={run_rc}; }}'
    prog = "\n".join(["set -euo pipefail", f'INSTALL_DIR="{tmp_path}/opt"; UPDATE_PREV="{tmp_path}/.prev-code"; UPDATE_TMP=""',
                      f'PREV_RETURN="{journal}"; PR_ON=1; PR_RC=0; PR_KEEP_SIGNALS=0',
                      'warn() { echo "WARN $*" >&2; }', *stubs.values(), sh_func(SRC, "update_rescue"),
                      "trap update_rescue EXIT", "false"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    return r, log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("soft", [True, False])
def test_a_failed_line_inside_a_capture_keeps_the_capture(soft):
    """Отказ записи строки в ловушке (OUT_SOFT) внутри захвата `$(…)` не уводит захваченное; вне ловушки —
    отказ, как прежде."""
    prog = "\n".join(["set -euo pipefail", "c_warn=''; c_off=''", f"OUT_SOFT={int(soft)}",
                      sh_func(SRC, "out_gone"), sh_func(SRC, "out_failed"), sh_func(SRC, "warn"),
                      'f() { warn DUMMY || { printf "%s" failed; return 0; }; printf "%s" kept; }',
                      'v="$(f 2>&-)"', 'printf "%s" "$v"'])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout == ("kept" if soft else "failed"), (r.stdout, r.stderr)


def test_the_trap_of_the_first_half_does_not_raise_the_parts_over_an_incomplete_tree(tmp_path):
    r, calls = _rescue(tmp_path, 2)
    assert calls == ["prev_return_run", "update_mark_clear", "update_work_drop"], calls
    # строка называет остаток прежнего кода; о частях не говорит — их запуск решает выход юнита установщика
    assert ".prev-code" in r.stderr, r.stderr


@pytest.mark.parametrize("run_rc", [0, 1])
def test_the_trap_of_the_first_half_raises_the_parts_over_the_returned_code(tmp_path, run_rc):
    r, calls = _rescue(tmp_path, run_rc)
    assert calls == ["prev_return_run", "parts_start", "update_mark_clear", "update_work_drop"], calls


# ── вторая половина ──────────────────────────────────────────────────────────

def test_a_bot_that_does_not_start_after_the_update_is_a_warning_not_a_return(tmp_path):
    host = _Host(tmp_path)
    r = host.post_update(env={"FAIL_START": BOT})
    assert host.whose() == "new" and f"{BOT} не запустился" in r.stderr, r.stdout + r.stderr
    assert not (host.data / "update-aborted").exists()


def test_an_agent_that_does_not_start_after_the_update_brings_the_old_version_back(tmp_path):
    host = _Host(tmp_path)
    r = host.run("__post_update", "0", env={"FAIL_START": AGENT})
    assert r.returncode == 1, r.stdout + r.stderr
    assert host.whose() == "old" and (host.data / "update-aborted").exists()


def test_a_guard_rollback_whose_parts_do_not_start_still_brings_the_old_version(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    r = host.guard(env={"FAIL_START": AGENT})
    assert host.whose() == "old" and (host.data / "update-rolled-back").exists()
    assert f"{AGENT} не запустился" in r.stderr, r.stderr


def test_the_wipe_takes_the_data_of_the_bot_too(tmp_path):
    host = _Host(tmp_path)
    ui = Path(str(tmp_path) + core_value("BOT_DATA_DIR"))
    ui.mkdir(parents=True, exist_ok=True); (ui / "state.json").write_text("{}\n", encoding="utf-8")
    r = host.run("__post_update", "1")
    assert r.returncode == 1 and "reconfigure" in r.stdout + r.stderr, r.stdout + r.stderr
    assert not ui.exists()


# ── пауза из запуска службы хоста, прерванная по сроку ───────────────────────

def test_parts_stopped_by_a_killed_rollback_are_raised_by_the_next_start_of_the_host_service(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    hook = host.tmp / "hook.sh"
    plain = hook.read_text(encoding="utf-8")
    hook.write_text(plain + "venv_rollback() { kill -KILL $$; }\n", encoding="utf-8")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard", "--start", run_rc=1)
    assert r.returncode == -9, r.stdout + r.stderr
    assert not [c for c in host.log() if c.startswith("systemctl start")], host.log()
    assert (host.rootdir / "parts-paused").exists()
    hook.write_text(plain, encoding="utf-8")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_guard", "--start", run_rc=1)
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert _at(log, f"systemctl start --no-block {AGENT}") < _at(log, f"systemctl start --no-block {BOT}"), log
    assert not (host.rootdir / "parts-paused").exists()


# ── откат набора и rollback ──────────────────────────────────────────────────

def test_a_failed_fleet_revert_arms_the_guard_again_for_the_rest_of_the_window(tmp_path):
    host = _Host(tmp_path)
    host.post_update(hold=True)
    os.remove(host.inst / ".prev-code" / "awgbot" / "__main__.py")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert", timer_rc=0)
    assert r.returncode == 1 and "неполон" in r.stderr, r.stdout + r.stderr
    log = host.log()
    run = [i for i, c in enumerate(log) if c.startswith("systemd-run") and "--on-active=10min" in c]
    assert run and _at(log, "systemctl stop awg-bot-update-guard.timer") < run[0] \
        < _at(log, f"systemctl start {AGENT}"), log


@pytest.mark.parametrize("part", [AGENT, BOT])
def test_the_result_of_rollback_is_one_line_per_part_and_no_done_after_a_warning(tmp_path, part):
    host = _Cross(tmp_path).sealed()
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback", env={"FAIL_START": part})
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert out.count(f"{part} не активен") == 1 and f"{part} не запустился" not in out, out
    assert "готово" not in out and "запущены не все службы" in out, out


def test_a_simple_command_that_fails_in_rollback_raises_the_parts(tmp_path):
    host = _Cross(tmp_path).sealed()
    _hook(host, "venv_prune() { return 1; }\n")
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    assert r.returncode != 0, r.stdout + r.stderr
    log = host.log()
    assert _at(log, f"systemctl stop {CORE}") < _at(log, f"systemctl start {AGENT}") < _at(log, f"systemctl start {BOT}"), log
    assert "откат прервался" in r.stderr and not (host.rootdir / "update-running").exists()
    assert re.search(r"код [1-9]", r.stderr), r.stderr
