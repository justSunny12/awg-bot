"""Граница доверия root ↔ части на диске (install/lib/parts.sh, install/lib/update.sh, awg-bot.sh): root не
пишет по именам в каталогах, которыми владеет часть, метки установки, которые агент не читает, лежат в каталоге
службы хоста, пользователь части принимается только системным, сборка окружения открыта частям, снятие
отдаёт оставляемые каталоги root до userdel.

Функции гоняются bash'ем из настоящего скрипта; systemctl, getent, useradd, runuser, chown — подставные с
журналом. Ссылки, подложенные «частью», — настоящие, во временном каталоге: цель проверяется на диске.

Цена ошибки: взломанный агент ставит на месте метки ссылку на /etc/shadow — root, пишущий метку по имени,
переписал бы цель; подложенная метка сторожа дала бы агенту решение root о возврате прежнего кода; чужой
пользователь с именем части получил бы её права; окружение под umask 077 — части не доходят до интерпретатора;
оставленная база с ничьим uid досталась бы следующему системному пользователю.
"""
from __future__ import annotations

import re
import stat
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import core_value, etc_globals, fake_cmd, flat, sh_func
from tests5.scripts._parts import CLI, GATE_OFF, INSTALLER, _func
from tests5.scripts.update.test_core_unit_script import _Units
from tests5.scripts.update.test_update_guard import _Host

pytestmark = pytest.mark.unit

AGENT = core_value("AGENT_USER")
BOT = core_value("BOT_USER")
SRC = flat()
TARGET = "DUMMY target of a planted link\n"
AGENT_MARKS = ("installed-digest", "update-guard", "update-rolled-back", "update-first-failed", "update-aborted")
ROOT_MARKS = ("update-post", "update-hold", "update-guard", "update-guard.lock", "update-running")


def _bash(prog: str, *, path: str = "/usr/bin:/bin", tmp: Path | None = None) -> subprocess.CompletedProcess:
    env = {"PATH": path}
    if tmp is not None:
        env["TMPDIR"] = str(tmp)
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=60, env=env)


def _plant(where: Path, names: tuple[str, ...], outside: Path) -> dict[str, Path]:
    """На месте каждого имени — ссылка на свой файл вне каталога; ответ — имя → цель."""
    outside.mkdir(parents=True, exist_ok=True)
    got = {}
    for name in names:
        target = outside / f"target-{name}"
        target.write_text(TARGET, encoding="utf-8")
        (where / name).symlink_to(target)
        got[name] = target
    return got


# ── метки для агента: временный файл root и переименование поверх имени ──────

@pytest.mark.parametrize("name", AGENT_MARKS)
def test_a_mark_for_the_agent_replaces_a_planted_link_and_leaves_its_target(tmp_path, name):
    data = tmp_path / "data"; data.mkdir()
    targets = _plant(data, (name,), tmp_path / "outside")
    r = _bash("\n".join(["set -euo pipefail", f"AGENT_USER={AGENT}", sh_func(SRC, "agent_mark_put"),
                         f'agent_mark_put "{data / name}" "DUMMY mark"$\'\\n\'']))
    assert r.returncode == 0, r.stderr
    assert targets[name].read_text(encoding="utf-8") == TARGET, "запись root ушла в цель ссылки"
    assert not (data / name).is_symlink() and (data / name).read_text(encoding="utf-8") == "DUMMY mark\n"
    assert stat.S_IMODE((data / name).stat().st_mode) == 0o600
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".awg-mark.")], "временный файл остался"


def test_a_link_to_a_folder_on_the_place_of_a_mark_does_not_take_the_mark_inside(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    folder = tmp_path / "outside-folder"; folder.mkdir()
    (data / "update-rolled-back").symlink_to(folder)
    r = _bash("\n".join(["set -euo pipefail", f"AGENT_USER={AGENT}", sh_func(SRC, "agent_mark_put"),
                         f'agent_mark_put "{data / "update-rolled-back"}" "{{}}"']))
    assert r.returncode == 0, r.stderr
    assert list(folder.iterdir()) == [], "метка легла внутрь каталога, на который указывала ссылка"
    assert (data / "update-rolled-back").read_text(encoding="utf-8") == "{}"


def test_a_mark_for_the_agent_is_given_to_the_agent_user(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "calls.log"
    fake_cmd(bin_dir / "getent", "exit 0\n")
    fake_cmd(bin_dir / "chown", f'echo "chown $*" >> "{log}"\nexit 0\n')
    r = _bash("\n".join(["set -euo pipefail", f"AGENT_USER={AGENT}", sh_func(SRC, "agent_mark_put"),
                         f'agent_mark_put "{data / "update-aborted"}" "{{}}"']), path=f"{bin_dir}:/usr/bin:/bin")
    assert r.returncode == 0, r.stderr
    words = log.read_text(encoding="utf-8").split()
    assert words[:3] == ["chown", "-h", f"{AGENT}:{AGENT}"] and "/.awg-mark." in words[3], words


def test_an_update_and_its_guard_leave_every_planted_link_target_intact(tmp_path):
    """Вторая половина и откат сторожем пишут метки — ни одна запись не идёт по ссылке в каталоге агента;
    метки только установщика ложатся в каталог службы хоста."""
    host = _Host(tmp_path)
    names = tuple(sorted(set(AGENT_MARKS + ROOT_MARKS + ("update-ok",))))
    targets = _plant(host.data, names, tmp_path / "outside")
    host.post_update()
    assert (host.rootdir / "update-guard").is_file() and (host.rootdir / "update-post").exists() is False
    assert (host.data / "update-guard").read_text(encoding="utf-8") \
        == (host.rootdir / "update-guard").read_text(encoding="utf-8"), "агент видит не ту отметку сторожа"
    host.guard()
    assert host.whose() == "old"
    for name, target in targets.items():
        assert target.read_text(encoding="utf-8") == TARGET, name
    assert not (host.data / "update-rolled-back").is_symlink()
    assert not (host.rootdir / "update-guard").exists() and not (host.data / "update-guard").exists()


def test_a_planted_guard_in_the_agent_folder_decides_nothing(tmp_path):
    """Отметка сторожа, подложенная в каталог агента, root не будит: решает только своя."""
    host = _Host(tmp_path)
    host.post_update()
    (host.rootdir / "update-guard").unlink()
    host.guard()
    assert host.whose() == "new" and (host.inst / ".prev-code").is_dir(), "подложенная отметка вернула прежний код"


# ── настройки частей: читает и пишет пользователь части ──────────────────────

def _runuser_log(bin_dir: Path, log: Path) -> None:
    fake_cmd(bin_dir / "getent", "exit 0\n")
    fake_cmd(bin_dir / "runuser", f'echo "runuser $*" >> "{log}"\nshift 3\nexec "$@"\n')


def test_settings_of_a_part_are_read_and_written_only_by_its_user(tmp_path):
    etc = tmp_path / "etc"; (etc / "agent").mkdir(parents=True)
    f = etc / "agent" / "network.yaml"
    f.write_text("server_port: 1  # DUMMY\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "calls.log"
    _runuser_log(bin_dir, log)
    r = _bash("\n".join(["set -euo pipefail", etc_globals(tmp_path, etc=etc), f"AGENT_USER={AGENT}; BOT_USER={BOT}",
                         'die() { echo "DIE $*" >&2; exit 1; }', sh_func(SRC, "part_owner"), sh_func(SRC, "yaml_set"),
                         f'yaml_set "{f}" server_port 2']), path=f"{bin_dir}:/usr/bin:/bin")
    assert r.returncode == 0, r.stderr
    assert f.read_text(encoding="utf-8").startswith("server_port: 2")
    calls = log.read_text(encoding="utf-8").splitlines()
    assert [c.split()[:5] for c in calls] == [["runuser", "-u", AGENT, "--", "cat"],
                                               ["runuser", "-u", AGENT, "--", "tee"]], calls


def test_seeding_does_not_touch_a_planted_link_in_the_part_folder(tmp_path):
    etc = tmp_path / "etc"; (etc / "agent").mkdir(parents=True); (etc / "bot").mkdir()
    tpl = Path(__file__).resolve().parents[3] / "conf" / "agent"
    first = sorted(p.name for p in tpl.glob("*.yaml"))[0]
    targets = _plant(etc / "agent", (first,), tmp_path / "outside")
    bin_dir = tmp_path / "bin"; bin_dir.mkdir()
    log = tmp_path / "calls.log"
    _runuser_log(bin_dir, log)
    r = _bash("\n".join(["set -euo pipefail", etc_globals(tmp_path, etc=etc), f"AGENT_USER={AGENT}; BOT_USER={BOT}",
                         f'INSTALL_DIR="{tpl.parents[1]}"', 'chown() { :; }; chmod() { :; }',
                         'die() { echo "DIE $*" >&2; exit 1; }; log() { :; }', sh_func(SRC, "seed_conf"), "seed_conf"]),
              path=f"{bin_dir}:/usr/bin:/bin")
    assert r.returncode == 0, r.stderr
    assert targets[first].read_text(encoding="utf-8") == TARGET
    assert not [c for c in log.read_text(encoding="utf-8").splitlines() if c.endswith(f"/{first}")], "копия по ссылке"


# ── пользователи частей: чужой не принимается ────────────────────────────────

def _users(tmp_path: Path, passwd: dict[str, str], groups: dict[str, str]) -> tuple[subprocess.CompletedProcess, list[str]]:
    bin_dir = tmp_path / "bin"; bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "users.log"
    cases_p = "".join(f'  {n}) echo "{v}"; exit 0 ;;\n' for n, v in passwd.items())
    cases_g = "".join(f'  {n}) echo "{v}"; exit 0 ;;\n' for n, v in groups.items())
    fake_cmd(bin_dir / "getent", f'if [ "$1" = passwd ]; then case "$2" in\n{cases_p}esac; exit 2; fi\n'
             f'case "$2" in\n{cases_g}esac\nexit 2\n')
    fake_cmd(bin_dir / "useradd", f'echo "useradd $*" >> "{log}"\nexit 0\n')
    r = _bash("\n".join(["set -euo pipefail", f"AGENT_USER={AGENT}; BOT_USER={BOT}; PARTS_AGENT_MADE=0",
                         'die() { echo "DIE $*" >&2; exit 1; }; log() { :; }',
                         sh_func(SRC, "parts_users"), "parts_users server", 'echo "MADE=$PARTS_AGENT_MADE"']),
              path=f"{bin_dir}:/usr/bin:/bin")
    return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])


def _pw(name: str, uid: int = 990, gid: int = 990, shell: str = "/usr/sbin/nologin") -> str:
    return f"{name}:x:{uid}:{gid}::/nonexistent:{shell}"


def test_a_standing_system_user_without_login_and_with_its_own_group_is_taken(tmp_path):
    r, calls = _users(tmp_path, {AGENT: _pw(AGENT), BOT: _pw(BOT, 991, 991, "/bin/false")},
                      {AGENT: f"{AGENT}:x:990:", BOT: f"{BOT}:x:991:"})
    assert r.returncode == 0 and "MADE=0" in r.stdout and calls == [], r.stderr


@pytest.mark.parametrize("entry, group", [
    (_pw(AGENT, 1000, 1000), f"{AGENT}:x:1000:"),           # человек, а не системный
    (_pw(AGENT, 990, 990, "/bin/bash"), f"{AGENT}:x:990:"),  # со входом
    (_pw(AGENT, 990, 100), f"{AGENT}:x:990:"),               # основная группа — чужая
    (_pw(AGENT, 990, 990), None),                            # своей группы нет
    (_pw(AGENT, 0, 0), f"{AGENT}:x:0:"),                     # root под именем части
], ids=["not-system", "login-shell", "other-group", "no-group", "root"])
def test_a_standing_user_that_is_not_a_part_user_stops_the_install(tmp_path, entry, group):
    r, calls = _users(tmp_path, {AGENT: entry, BOT: _pw(BOT, 991, 991)},
                      {BOT: f"{BOT}:x:991:", **({AGENT: group} if group else {})})
    assert r.returncode != 0 and "DIE" in r.stderr and AGENT in r.stderr, r.stderr
    assert calls == []


def test_a_group_left_without_its_user_becomes_the_primary_group(tmp_path):
    r, calls = _users(tmp_path, {BOT: _pw(BOT, 991, 991)}, {AGENT: f"{AGENT}:x:990:", BOT: f"{BOT}:x:991:"})
    assert r.returncode == 0 and "MADE=1" in r.stdout, r.stderr
    assert len(calls) == 1 and f" -g {AGENT} " in calls[0] and "--user-group" not in calls[0], calls


def test_a_new_agent_user_restarts_a_running_host_service(tmp_path):
    """Служба хоста берёт uid и группу сокета агента на старте: заведённый сейчас пользователь агента без её
    перезапуска до сокета не дошёл бы."""
    made = _Units(tmp_path / "made", SRC, pre="PARTS_AGENT_MADE=1")
    assert made.run.returncode == 0, made.run.stderr
    assert f"systemctl try-restart {core_value('CORE_SERVICE')}" in made.log.read_text(encoding="utf-8")
    plain = _Units(tmp_path / "plain", SRC, pre="PARTS_AGENT_MADE=0")
    assert f"try-restart {core_value('CORE_SERVICE')}" not in plain.log.read_text(encoding="utf-8")


# ── песочница агента и бота ──────────────────────────────────────────────────

@pytest.mark.parametrize("which", ["agent", "bot"])
def test_the_part_sandbox_closes_devices_kernel_and_namespaces(tmp_path, which):
    u = _Units(tmp_path, SRC)
    assert u.run.returncode == 0, u.run.stderr
    for key in ("ProtectHome", "PrivateDevices", "ProtectKernelTunables", "ProtectKernelModules", "ProtectKernelLogs",
                "ProtectControlGroups", "RestrictSUIDSGID", "LockPersonality", "RestrictNamespaces"):
        assert u.values(which, key) == ["yes"], key
    assert u.values(which, "UMask") == ["0077"]


# ── окружение Python под чужим umask ─────────────────────────────────────────

def test_the_environment_is_open_to_the_parts_under_a_closed_umask(tmp_path):
    inst = tmp_path / "opt"; inst.mkdir()
    py = tmp_path / "python3"
    py.write_text('#!/bin/sh\ncase "$1 $2" in\n'
                  '  "-m venv") mkdir -p "$3/bin" "$3/lib"; cp "$0" "$3/bin/python" ;;\n'
                  '  "-m pip") d="$(dirname "$0")/.."; mkdir -p "$d/lib/pkg"; : > "$d/lib/pkg/mod.py" ;;\n'
                  '  "-c "*) echo "(3, 12)" ;;\nesac\nexit 0\n', encoding="utf-8")
    py.chmod(0o755)
    r = _bash("\n".join(["set -euo pipefail", f'INSTALL_DIR="{inst}"; PYBIN="{py}"',
                         'log() { :; }; die() { echo "DIE $*" >&2; exit 1; }; venv_prune() { :; }',
                         'venv_switch() { echo "$1" > "$INSTALL_DIR/next"; }',
                         sh_func(SRC, "venv_build_next"), sh_func(SRC, "build_venv"), sh_func(SRC, "code_bytecode"),
                         "umask 077", "build_venv", 'echo "UMASK=$(umask)"']))
    assert r.returncode == 0, r.stderr
    assert "UMASK=0077" in r.stdout, "umask вызывающего не вернулся"
    env = Path((inst / "next").read_text(encoding="utf-8").strip())
    for rel, mode in (("bin/python", 0o755), ("lib", 0o755), ("lib/pkg", 0o755), ("lib/pkg/mod.py", 0o644)):
        assert stat.S_IMODE((env / rel).stat().st_mode) == mode, rel


# ── автозагрузка и перенастройка ─────────────────────────────────────────────

@pytest.mark.parametrize("state, enabled", [("disabled", True), ("enabled", False)])
def test_the_update_puts_the_host_service_and_the_agent_on_autostart_when_they_are_off(tmp_path, state, enabled):
    log = tmp_path / "calls.log"
    r = _bash("\n".join(["set -euo pipefail", f"CORE_SERVICE={core_value('CORE_SERVICE')}",
                         f"AGENT_SERVICE={core_value('AGENT_SERVICE')}",
                         f'systemctl() {{ echo "systemctl $*" >> "{log}"; [ "$1" = is-enabled ] && echo {state}; return 0; }}',
                         "ok() { :; }; warn() { :; }; sbin_copies() { :; }; is_gateway_role() { return 0; }",
                         sh_func(SRC, "ensure_host_autostart"), "ensure_host_autostart"]))
    assert r.returncode == 0, r.stderr
    got = [c for c in log.read_text(encoding="utf-8").splitlines() if c.startswith("systemctl enable")]
    want = [f"systemctl enable {core_value('CORE_SERVICE')}", f"systemctl enable {core_value('AGENT_SERVICE')}"]
    assert got == (want if enabled else []), got


def test_reconfiguring_leaves_an_agent_stopped_by_hand_and_says_how_to_start_it(tmp_path):
    log = tmp_path / "calls.log"
    r = _bash("\n".join(["set -euo pipefail", f"AGENT_SERVICE={core_value('AGENT_SERVICE')}",
                         f'systemctl() {{ echo "systemctl $*" >> "{log}"; [ "$1" = is-active ] && return 3; return 0; }}',
                         'ok() { echo "OK $*"; }; warn() { echo "WARN $*"; }; log() { :; }; sleep() { :; }',
                         sh_func(SRC, "agent_up"), "agent_up try"]))
    assert r.returncode == 0, r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert not [c for c in calls if "restart" in c or " start " in c], calls
    assert f"systemctl start {core_value('AGENT_SERVICE')}" in r.stdout and "journalctl" not in r.stdout


# ── снятие и снос ────────────────────────────────────────────────────────────

def _uninstall(tmp_path, role: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Настоящий cmd_uninstall установки роли `role` (пусто — роль не прочитана); учётная запись бота на хосте есть."""
    log = tmp_path / "calls.log"
    etc = tmp_path / "etc"
    for d in (etc / "agent", etc / "bot", tmp_path / "data", tmp_path / "ui"):
        d.mkdir(parents=True)
    prog = "\n".join([
        "set -euo pipefail", etc_globals(tmp_path, etc=etc),
        f'DATA_DIR="{tmp_path / "data"}"; BOT_DATA_DIR="{tmp_path / "ui"}"; SELF_LINK="{tmp_path / "link"}"',
        f"SERVICE=awg-bot; AGENT_SERVICE={core_value('AGENT_SERVICE')}; CORE_SERVICE={core_value('CORE_SERVICE')}",
        f"AGENT_USER={AGENT}; BOT_USER={BOT}", f'SELF_PATH="{tmp_path / "self"}"; SELF_DIR="{tmp_path}"',
        f'UNIT_PATH=/u1; CORE_UNIT_PATH=/u2; AGENT_UNIT_PATH=/u3; TARGET_PATH=/u4; INSTALL_DIR="{tmp_path / "opt"}"',
        f'_j() {{ echo "$*" >> "{log}"; }}',
        "systemctl() { _j systemctl $*; }; userdel() { _j userdel $*; }; chown() { _j chown $*; }",
        "rm() { _j rm $*; }; cp() { _j cp; exit 0; }; mkdir() { :; }; mktemp() { echo /nonexistent; }",
        "require_root() { :; }; confirm() { return 0; }; warn() { _j WARN $*; }; getent() { return 0; }; log() { :; }; ok() { :; }",
        f"install_role() {{ {f'echo {role}' if role else 'return 1'}; }}", "update_guard_disarm() { :; }; prev_data_gone() { :; }",
        _func(CLI, "engine_copy"), _func(CLI, "cmd_uninstall"), GATE_OFF, "cmd_uninstall"])
    r = _bash(prog)
    assert r.returncode == 0, r.stderr
    return r, log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("role, dels", [("gateway", [AGENT]), ("", [AGENT])], ids=["gateway", "unread-role"])
def test_an_account_that_may_not_be_ours_survives_the_uninstall(tmp_path, role, dels):
    """На шлюзе части бота нет: учётная запись и юнит с её именем — чужие, снятие их не трогает. Роль не
    прочитана — не узнать, чья запись: остаётся и названа строкой."""
    _r, calls = _uninstall(tmp_path, role)
    assert [c.split()[-1] for c in calls if c.startswith("userdel")] == dels, calls
    named = [c for c in calls if c.startswith("WARN") and f"userdel {BOT}" in c]
    assert len(named) == (0 if role else 1), calls
    if role == "gateway":
        assert "systemctl disable --now awg-bot" not in calls, calls
        assert "rm -f /u2 /u3 /u4" in calls and not [c for c in calls if "/u1" in c], calls


def test_uninstall_takes_the_units_away_and_gives_the_part_folders_to_root_before_userdel(tmp_path):
    """Прогоном: юниты частей — прочь, затем оставляемые каталоги частей — root, затем userdel."""
    _r, calls = _uninstall(tmp_path, "server")
    for unit in ("awg-bot", core_value("AGENT_SERVICE"), core_value("CORE_SERVICE")):
        assert f"systemctl disable --now {unit}" in calls, calls
    units = calls.index("rm -f /u1 /u2 /u3 /u4")
    chowns = [i for i, c in enumerate(calls) if c.startswith("chown -R -h root:root")]
    dels = [i for i, c in enumerate(calls) if c.startswith("userdel")]
    assert {calls[i].split()[-1] for i in chowns} == {str(tmp_path / n) for n in ("data", "ui", "etc/agent", "etc/bot")}
    assert len(dels) == 2 and units < min(chowns) and max(chowns) < min(dels), calls


def test_every_part_folder_is_removed_by_uninstall_and_by_the_wiping_installer():
    """Сторож: каждый каталог, который заводит parts_dirs, снимает и хвост снятия (вопросом о данных), и снос
    установщиком — сам или каталогом над ним."""
    body = sh_func(SRC, "parts_dirs")
    made = re.search(r'mkdir -p ((?:"\$[A-Z_]+" ?)+)"\$\{own\[@\]\}"', body)
    own = re.findall(r'own\+?=\(([^)]*)\)', body)
    assert made and own, body
    names = re.findall(r'\$([A-Z_]+)', " ".join([made.group(1), *own]))
    assert {"ETC_DIR", "CORE_CONF", "DATA_DIR", "BOT_DATA_DIR", "AGENT_CONF", "BOT_CONF"} == set(names), names
    tail = sh_func(SRC, "cmd_post_uninstall")
    wipe = _func(INSTALLER, "wipe_previous")
    tail_rm = " ".join(re.findall(r"rm -rf ([^;}\n]+)", tail))
    wipe_rm = " ".join(re.findall(r"rm -rf ([^;}\n#]+)", wipe))
    for name in names:
        value = core_value(name) if re.search(rf'^{name}="/', CLI, re.M) else None
        parent = "ETC_DIR" if name in ("AGENT_CONF", "BOT_CONF", "CORE_CONF") else name
        assert f'"${parent}"' in tail_rm, (name, tail_rm)
        literal = value or core_value(parent)
        assert f'"${parent}"' in wipe_rm or literal in wipe_rm, (name, wipe_rm)
