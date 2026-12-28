"""Части в обновлении, откате и стороже (install/lib/parts.sh, install/lib/update.sh, updpost.sh, updguard.sh, updhold.sh, install/lib/rollback.sh).

Под агентом и ботом код меняется, только пока они стоят: стоп — бот, затем агент, затем служба хоста
(core_stop); запуск — агент (он поднимает и службу хоста), затем бот. Перед каждым запуском частей файлы,
которые root положил в их каталоги (метки, возвращённые настройки и база), отдаются их пользователям.
Откат из ExecStartPre службы хоста её саму не трогает: работающих агента и бота останавливает до подмены
кода и поднимает после, не дожидаясь. Шаги окружения новой версии заводят пользователей и каталоги
частей раньше юнитов.

Скрипт настоящий целиком (обвязки test_update_guard._Host и test_update_prev_data._Cross) или функциями
по тексту; getent, chown, runuser, useradd — подставные с журналом; find видит файлы теста файлами root.

Цена ошибки: агент, оставленный работать при подмене кода, — прежний агент против новой службы хоста
(привет не примется) или над чужой базой; метка root 0600 в каталоге агента — агент её не прочтёт
(об откате и оборванном обновлении никто не узнает); обновление с хоста без пользователей частей —
юниты для пользователей, которых нет, и отказ сырой строкой.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_funcs, core_value, etc_globals, fake_cmd, find_as_root, flat, put_core_env, sh_func
from tests5.scripts.update.test_update_guard import _exe, _Host
from tests5.scripts.update.test_update_prev_data import _Cross

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_SERVICE")
BOT = core_value("SERVICE")
CORE = core_value("CORE_SERVICE")
AGENT_USER = core_value("AGENT_USER")
BOT_USER = core_value("BOT_USER")
SRC = flat()


def _parts_owned(host: _Host) -> None:
    """Пользователи частей на хосте есть; chown пишет в журнал, чему меняет владельца."""
    _exe(host.bin / "getent", '#!/bin/sh\ncase "$1 $2" in '
         f'"passwd {AGENT_USER}"|"passwd {BOT_USER}") echo "$2:x:990:990::/nonexistent:/usr/sbin/nologin" ;;\n'
         '*) exit 2 ;; esac\n')
    _exe(host.bin / "chown", '#!/bin/sh\necho "chown $*" >> "$CALLS"\n')
    find_as_root(host.bin)
    _exe(host.bin / "runuser", '#!/bin/sh\nshift 2\n[ "$1" = -- ] && shift\nexec "$@"\n')


def _at(log: list[str], line: str) -> int:
    assert line in log, f"нет «{line}» в журнале: {log}"
    return log.index(line)


def _given(log: list[str], what: Path, user: str, *, before: str | None = None) -> list[str]:
    """`what` отдан `user` до строки `before` (нет — по всему журналу); ответ — имена отданного вместе с ним
    из лежащего прямо в нём."""
    end = _at(log, before) if before else len(log)
    args = [a for c in log[:end] if c.startswith(f"chown -h {user}:{user} ") for a in c.split()[3:]]
    assert str(what) in args, f"владелец {what} не отдан {user} до «{before}»: {log}"
    return [Path(a).name for a in args if Path(a).parent == what]


def _stopped_then_started(log: list[str]) -> None:
    """Стоп — бот, агент, служба хоста; запуск после — агент, затем бот."""
    stop_bot, stop_agent, stop_core = (_at(log, f"systemctl stop {BOT}"), _at(log, f"systemctl stop {AGENT}"),
                                       _at(log, f"systemctl stop {CORE}"))
    assert stop_bot < stop_agent < stop_core < _at(log, f"systemctl start {AGENT}") < _at(log, f"systemctl start {BOT}"), log


# ── сторож по тексту: кто останавливает и запускает агента и бота ────────────

def test_the_bot_and_the_agent_are_stopped_and_started_only_by_the_part_functions():
    """systemctl с юнитом бота или агента — только в функциях частей, юнитах установки, автозагрузке, снятии и
    статусе; новый `systemctl start "$SERVICE"` где-то ещё — запуск мимо порядка и мимо приведения владельцев."""
    # is-enabled у запуска и проверки: выключенный юнит бота (его выключает служба хоста) не поднимается
    allowed = {"parts_stop": ["stop"], "parts_start": ["is-enabled", "start"], "parts_check": ["is-active", "is-enabled"],
               "parts_up": ["is-active", "show"], "install_unit": ["enable", "try-restart"],
               # агент, остановленный человеком, перенастройка не поднимает — строкой говорит, как поднять
               "agent_up": ["is-active", "start"],
               # ожидание сокета: упавший юнит (failed) — только чтение, ждать срок незачем
               "agent_ready": ["is-failed"],
               "ensure_host_autostart": ["enable", "is-enabled"], "cmd_uninstall": ["disable"],
               # бот с юнитом, снятым с автозагрузки (адаптер Telegram выключен), — не сбой части: тот же признак,
               # что у проверки частей после запуска
               "cmd_status": ["is-active", "is-enabled"],
               # служебное подключение шлюза командой: не активный агент поднимается до сопряжения — только чтение
               "cmd_gw_join": ["is-active"],
               # отказ восстановления до остановки частей: работающий агент скажет причину из маркера только
               # новым процессом (замок установки занят — части ведёт обновление, их не трогают)
               "restore_exit": ["try-restart"]}
    seen: dict[str, set[str]] = {}
    for m in re.finditer(r"^([a-z_]+)\(\) \{.*?^\}$", SRC, re.S | re.M):
        for v in re.findall(r'systemctl\s+(?:--\S+\s+)*([a-z-]+)[^\n]*'
                            r'(?:\$SERVICE\b|\$\{SERVICE\}|\$AGENT_SERVICE\b|\$\{AGENT_SERVICE\})', m.group(0)):
            seen.setdefault(m.group(1), set()).add(v)
    assert {k: sorted(v) for k, v in seen.items()} == allowed, seen


def test_the_parts_are_stopped_only_where_the_code_changes_and_the_host_service_right_after():
    """parts_stop — только пути смены кода; за ним везде, кроме отката и удержания из запуска службы хоста, —
    core_stop и проверка, что части стоят (parts_down: их могла поднять операция службы хоста, начатая до её
    останова). Удержание (план остался) — за остановом частей сразу останов службы хоста заданием: это её
    ExecStartPre, задание снимет его самого."""
    callers = {}
    for m in re.finditer(r"^([a-z_]+)\(\) \{.*?^\}$", SRC, re.S | re.M):
        lines = [ln.strip() for ln in m.group(0).splitlines()]
        at = [i for i, ln in enumerate(lines) if re.search(r"(?:^|;\s*)parts_stop$", ln)]
        if at and m.group(1) != "parts_stop":
            callers[m.group(1)] = [lines[i + 1:i + 3] for i in at]
    assert set(callers) == {"cmd_update", "post_update_rescue", "update_guard_rollback", "cmd_update_revert",
                            "cmd_rollback", "parts_pause", "parts_down", "cmd_restore_yes",
                            "prev_return_hold_start"}, callers
    hold = callers["prev_return_hold_start"]
    assert len(hold) == 1 and hold[0][0] == 'systemctl stop --no-block "$CORE_SERVICE" 2>/dev/null || true', hold
    for name, after in callers.items():
        # восстановление из копии: между остановом частей и службы хоста — вход слияния агента, который
        # служба хоста не трогает; core_stop и parts_down идут следом за ним
        if name not in ("parts_pause", "parts_down", "cmd_restore_yes", "prev_return_hold_start"):
            assert after == [["core_stop", "parts_down"]], (name, after)
    body = re.search(r"^cmd_restore_yes\(\) \{.*?^\}$", SRC, re.S | re.M).group(0)
    assert re.search(r"^\s*parts_stop\n.*^\s*core_stop\n\s*parts_down$", body, re.S | re.M), body


# ── пути обновления и отката: порядок и владельцы ────────────────────────────

def test_the_second_half_gives_the_agent_its_files_before_it_starts(tmp_path):
    host = _Host(tmp_path)
    _parts_owned(host)
    host.post_update()
    log = host.log()
    start = f"systemctl start {AGENT}"
    assert "update-guard" in _given(log, host.data, AGENT_USER, before=start), "отметка сторожа — не агенту"
    assert "network.yaml" in _given(log, host.conf, AGENT_USER, before=start)
    assert _at(log, start) < _at(log, f"systemctl start {BOT}"), log


def test_a_guard_rollback_gives_its_mark_to_the_agent_and_brings_both_parts_back(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    _parts_owned(host)
    host.guard()
    log = host.log()
    assert host.whose() == "old"
    _stopped_then_started(log)
    assert [c for c in log if c.startswith(f"chown -h {AGENT_USER}:{AGENT_USER} ") and "/.awg-mark." in c], log
    assert "update-rolled-back" in _given(log, host.data, AGENT_USER, before=f"systemctl start {AGENT}")


def test_a_rollback_from_the_start_of_the_host_service_after_a_reboot_gives_the_files_to_the_agent(tmp_path):
    """После загрузки агент и бот ещё не работают: их не трогают — они стартуют сами после службы хоста, а
    файлы, которые откат положил в каталог агента, к тому времени уже его."""
    host = _Host(tmp_path)
    host.post_update()
    _parts_owned(host)
    host.guard("--start", run_rc=1, agent_rc=3)
    log = host.log()
    assert host.whose() == "old"
    assert not [c for c in log if re.match(rf"systemctl (start|stop) .*\b({AGENT}|{BOT})$", c)], log
    assert "update-rolled-back" in _given(log, host.data, AGENT_USER)


def test_a_rollback_from_the_start_of_the_host_service_with_running_parts_owns_before_it_brings_them_back(tmp_path):
    host = _Host(tmp_path)
    host.post_update()
    _parts_owned(host)
    host.guard("--start", run_rc=1)
    log = host.log()
    up = f"systemctl start --no-block {AGENT}"
    assert _at(log, f"systemctl stop {BOT}") < _at(log, f"systemctl stop {AGENT}") < _at(log, up) \
        < _at(log, f"systemctl start --no-block {BOT}"), log
    assert "update-rolled-back" in _given(log, host.data, AGENT_USER, before=up)


def test_a_fleet_revert_owns_and_brings_both_parts_back(tmp_path):
    host = _Host(tmp_path)
    host.post_update(hold=True)
    host.mark(host.new)
    host.guard()
    _parts_owned(host)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    assert host.whose() == "old"
    _stopped_then_started(log)
    _given(log, host.data, AGENT_USER, before=f"systemctl start {AGENT}")
    _given(log, host.conf, AGENT_USER, before=f"systemctl start {AGENT}")


def test_a_rollback_gives_the_returned_base_and_settings_to_the_agent_before_it_starts(tmp_path):
    host = _Cross(tmp_path).sealed()
    _parts_owned(host)
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    log = host.log()
    _stopped_then_started(log)
    start = f"systemctl start {AGENT}"
    assert "bot.db" in _given(log, host.data, AGENT_USER, before=start), "возвращённая база — не агенту"
    assert "network.yaml" in _given(log, host.conf, AGENT_USER, before=start), "возвращённые настройки — не агенту"


def test_on_the_gateway_the_update_and_its_return_touch_no_awg_bot_unit(tmp_path):
    """Юнита бота установка на шлюзе не заводит: юнит с этим именем там чужой — ни обновление, ни возврат сторожем
    его не останавливают, не запускают и не спрашивают; агент проходит свой стоп и запуск."""
    host = _Host(tmp_path)
    put_core_env(host.etc, "gateway")
    host.post_update()
    host.guard()
    log = host.log()
    assert host.whose() == "old"
    assert f"systemctl stop {AGENT}" in log and f"systemctl start {AGENT}" in log, log
    assert not [c for c in log if c.startswith("systemctl") and c.split()[-1] in (BOT, f"{BOT}.service")], log


def test_a_broken_second_half_leaves_its_mark_to_the_agent_and_brings_both_parts_back(tmp_path):
    host = _Host(tmp_path)
    _parts_owned(host)
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write('ensure_host_autostart() { die "DUMMY: шаг отказал"; }\n')
    r = host.run("__post_update", "0")
    assert r.returncode == 1, r.stdout + r.stderr
    log = host.log()
    assert host.whose() == "old"
    _stopped_then_started(log)
    assert "update-aborted" in _given(log, host.data, AGENT_USER, before=f"systemctl start {AGENT}")


def test_a_broken_first_half_gives_its_mark_to_the_agent(tmp_path):
    """Отказ первой половины службу не перезапускает: метка — агенту сразу, при работающем агенте."""
    data = tmp_path / "data"; data.mkdir()
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "calls.log"
    fake_cmd(bin_dir / "getent", f'[ "$2" = "{AGENT_USER}" ] && exit 0\nexit 2\n')
    fake_cmd(bin_dir / "chown", f'echo "chown $*" >> "{log}"\nexit 0\n')
    prog = "\n".join([
        "set -euo pipefail", f'AGENT_USER="{AGENT_USER}"; UPDATE_LOCK_MINE=1; UPDATE_TMP=""; UPDATE_NEWVER=5.0.1',
        f'UPDATE_EARLY_FAIL="{data}/update-first-failed"; UPDATE_RUNNING="{tmp_path}/update-running"',
        f'INSTALL_DIR="{tmp_path}/opt"',
        *(sh_func(SRC, n) for n in ("agent_mark_put", "update_mark_clear", "update_work_drop", "update_first_exit")),
        "update_first_exit 1"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin", "TMPDIR": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    assert (data / "update-first-failed").read_text(encoding="utf-8") == "5.0.1\n"
    words = log.read_text(encoding="utf-8").split()
    assert words[:3] == ["chown", "-h", f"{AGENT_USER}:{AGENT_USER}"] and "/.awg-mark." in words[3], words


# ── шаги окружения новой версии: части — до юнитов ───────────────────────────

_ENV_STUBS = ("ensure_python", "ensure_ping", "ensure_time_sync", "build_venv", "install_unit", "ensure_awg_module_loaded",
              "adopt_resolver", "ensure_host_autostart")


def _env_steps(tmp_path: Path, *, refuse_user: str = "", refuse_chown: str = "",
               role: str | None = "server") -> tuple[subprocess.CompletedProcess, list[str]]:
    """Настоящие update_env_steps, parts_users, parts_dirs, parts_owners и seed_conf на хосте без пользователей
    частей; useradd заводит запись в подставной таблице getent (отказ — на имени `refuse_user`), chown отказывает
    на первом аргументе `refuse_chown` (`seed` — на любом вызове после юнитов: досев). `role` — роль в core.env (`None` — роли нет)."""
    inst = tmp_path / "opt"
    for part, name in (("agent", "network.yaml"), ("bot", "bot.yaml")):
        (inst / "conf" / part).mkdir(parents=True)
        (inst / "conf" / part / name).write_text("DUMMY: template\n", encoding="utf-8")
    put_core_env(tmp_path / "etc", role)
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "calls.log"; log.write_text("", encoding="utf-8")
    users = tmp_path / "users"; users.write_text("", encoding="utf-8")
    fake_cmd(bin_dir / "getent", f'grep "^$2:" "{users}" && exit 0\nexit 2\n')
    fake_cmd(bin_dir / "useradd", f'for a in "$@"; do last="$a"; done\n[ "$last" = "{refuse_user}" ] && exit 9\n'
             f'echo "$last:x:990:990::/nonexistent:/usr/sbin/nologin" >> "{users}"\necho "useradd $last" >> "{log}"\n')
    refuse = (f'grep -qx install_unit "{log}" && exit 1\n' if refuse_chown == "seed"
              else f'[ "$1" = "{refuse_chown}" ] && exit 1\n')
    fake_cmd(bin_dir / "chown", f'{refuse}echo "chown $*" >> "{log}"\nexit 0\n')
    find_as_root(bin_dir)
    fake_cmd(bin_dir / "runuser", '[ "$1" = -u ] && shift 2\n[ "$1" = -- ] && shift\nexec "$@"\n')
    prog = "\n".join([
        "set -euo pipefail", etc_globals(tmp_path, etc=tmp_path / "etc"),
        f'INSTALL_DIR="{inst}"; DATA_DIR="{tmp_path}/data"; BOT_DATA_DIR="{tmp_path}/bot-ui"',
        f'AGENT_USER="{AGENT_USER}"; BOT_USER="{BOT_USER}"; PARTS_AGENT_MADE=0',
        'die() { echo "DIE $*" >&2; exit 1; }; log() { :; }; ok() { :; }; warn() { echo "WARN $*" >&2; }',
        re.search(r"^GW_AGENT_CONF=.*$", SRC, re.M).group(0),          # type: ignore[union-attr]
        core_funcs(SRC), sh_func(SRC, "install_role"),
        *(f'{n}() {{ echo {n} >> "{log}"; }}' for n in _ENV_STUBS),
        *(sh_func(SRC, n) for n in ("parts_users", "parts_dirs", "parts_owners", "parts_give", "seed_conf",
                                    "update_env_steps")),
        "update_env_steps"])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    return r, log.read_text(encoding="utf-8").splitlines()


def test_the_new_version_makes_the_part_users_and_folders_before_its_units(tmp_path):
    r, calls = _env_steps(tmp_path)
    assert r.returncode == 0, r.stderr
    made = [c for c in calls if c.startswith("useradd ")]
    assert made == [f"useradd {AGENT_USER}", f"useradd {BOT_USER}"], calls
    owned = calls.index(f"chown -h {AGENT_USER}:{AGENT_USER} {tmp_path}/etc/agent")
    assert calls.index(made[-1]) < owned < calls.index("install_unit"), calls
    assert calls[-1] == "ensure_host_autostart", calls
    assert (tmp_path / "etc" / "agent" / "network.yaml").is_file() and (tmp_path / "etc" / "bot" / "bot.yaml").is_file()


def test_the_new_version_on_the_gateway_makes_no_bot_user_and_no_bot_folders(tmp_path):
    r, calls = _env_steps(tmp_path, role="gateway")
    assert r.returncode == 0, r.stderr
    assert [c for c in calls if c.startswith("useradd ")] == [f"useradd {AGENT_USER}"], calls
    assert "install_unit" in calls and calls[-1] == "ensure_host_autostart", calls
    assert not (tmp_path / "etc" / "bot").exists() and not (tmp_path / "bot-ui").exists()


def test_without_a_role_the_update_stops_before_any_user_or_unit(tmp_path):
    """Роль не прочитана: угаданная завела бы на шлюзе часть бота — отказ словами раньше пользователей."""
    r, calls = _env_steps(tmp_path, role=None)
    assert r.returncode == 1 and "AWG_CORE_ROLE" in r.stderr, r.stderr
    assert "install_unit" not in calls and not [c for c in calls if c.startswith("useradd")], calls


@pytest.mark.parametrize("who", [AGENT_USER, BOT_USER])
def test_a_refused_useradd_stops_the_update_with_words_before_any_unit(tmp_path, who):
    r, calls = _env_steps(tmp_path, refuse_user=who)
    assert r.returncode == 1 and "DIE" in r.stderr and who in r.stderr, r.stderr
    assert "install_unit" not in calls, calls


def test_a_refused_owner_of_a_seeded_folder_stops_with_words(tmp_path):
    """Смена владельца каталога настроек при досеве отказала — отказ словами с путём, не сырой код chown."""
    r, calls = _env_steps(tmp_path, refuse_chown="seed")
    assert r.returncode == 1, r.stderr
    lines = [ln for ln in r.stderr.splitlines() if ln.startswith("DIE ")]
    assert len(lines) == 1 and f"{tmp_path}/etc/agent" in lines[0], r.stderr
    assert not (tmp_path / "etc" / "agent" / "network.yaml").exists()


def test_a_refused_owner_of_the_part_folders_stops_with_words_before_any_unit(tmp_path):
    r, calls = _env_steps(tmp_path, refuse_chown="-h")
    assert r.returncode == 1 and [ln for ln in r.stderr.splitlines() if ln.startswith("DIE ")], r.stderr
    assert "install_unit" not in calls, calls
