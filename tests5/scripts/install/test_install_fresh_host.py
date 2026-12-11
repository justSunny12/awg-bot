"""Свежая установка на чистом хосте: окружение Python без модуля venv, шлюз без команды
подключения, режимы каталогов настроек и данных.

Первый прогон сервера идёт настоящими `cmd_reconfigure`, `ensure_venv_ready` и сборкой
окружения; остальные шаги — журналом. Python, его `-m venv` и `apt-get` — подставные:
модуль venv «появляется», когда пакет `python3.X-venv` поставлен. Отказ шлюза — настоящий
кусок установщика от проверки прежней линии до создания каталогов, хост — временный корень.

Цена ошибки: на Debian 13 без `python3-venv` свежая установка сервера — единственный путь
на эту линию — обрывалась на сборке окружения; шлюз без команды подключения оставлял
каталоги, код и ссылку, а каталог настроек с токеном бота был открыт на чтение всем.
"""
from __future__ import annotations

import stat
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import etc_globals, flat, put_core_env
from tests5.scripts._parts import GATE_OFF, INSTALLER, _func

pytestmark = pytest.mark.unit

# ── первый прогон сервера без модуля venv ───────────────────────────────────

_LOGGED = ("require_root", "tty_here", "ensure_resolver_sets", "ensure_fw_tools", "ensure_awg_kernel", "ensure_ping", "seed_conf", "core_env_seed",
           "ensure_awg_server", "ensure_resolver", "configure_topology", "configure_topology_auto", "install_unit",
           "bot_step", "admin_first_code", "print_map", "cleanup_delivery", "release_first_keep", "venv_prune", "parts_users", "parts_dirs", "agent_up")


def _python(path: Path, marker: Path, log: Path) -> None:
    """Python 3.13 без ensurepip, пока нет `marker`; `-m venv` без модуля отвечает так, как
    отвечает настоящий, а с модулем кладёт окружение, чей python пишет вызовы pip в журнал."""
    path.write_text(
        "#!/bin/sh\n"
        f'M="{marker}"; L="{log}"\n'
        'if [ "$1" = "-c" ]; then\n'
        '  case "$2" in\n'
        '    *ensurepip*) if [ -f "$M" ]; then exit 0; fi; exit 1 ;;\n'
        '    *version_info*) echo 3.13; exit 0 ;;\n'
        '  esac\n'
        'fi\n'
        'if [ "$1 $2" = "-m venv" ]; then\n'
        '  if [ ! -f "$M" ]; then\n'
        '    echo "The virtual environment was not created successfully because ensurepip is not available." >&2\n'
        '    exit 1\n'
        '  fi\n'
        '  mkdir -p "$3/bin"\n'
        '  printf \'#!/bin/sh\\necho "pip $*" >> "%s"\\n\' "$L" > "$3/bin/python"; chmod 755 "$3/bin/python"\n'
        '  echo "venv $3" >> "$L"; exit 0\n'
        'fi\n'
        'exit 2\n', encoding="utf-8")
    path.chmod(0o755)


def _first_run(tmp_path: Path) -> tuple[subprocess.CompletedProcess, list[str], Path]:
    inst = tmp_path / "opt"
    (inst / "awgbot").mkdir(parents=True)
    (inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    (inst / "requirements.txt").write_text("aiohttp\n", encoding="utf-8")
    log, marker, bin_dir = tmp_path / "calls.log", tmp_path / "venv-module", tmp_path / "bin"
    bin_dir.mkdir()
    py = bin_dir / "python3.13"
    _python(py, marker, log)
    apt = bin_dir / "apt-get"
    apt.write_text(f'#!/bin/sh\necho "apt-get $*" >> "{log}"\n'
                   f'case "$*" in *python3.13-venv*) : > "{marker}" ;; esac\nexit 0\n', encoding="utf-8")
    apt.chmod(0o755)
    src = flat()
    steps = "".join(f'{n}() {{ echo "{n}" >> "{log}"; }}\n' for n in _LOGGED)
    prog = "\n".join([
        "set -euo pipefail",
        f'INSTALL_DIR="{inst}"; {etc_globals(tmp_path, etc=tmp_path / "etc")}',
        f'DATA_DIR="{tmp_path / "data"}"; SERVICE=awg-bot; CORE_SERVICE=awg-core; GW_JOIN=""; CORE_ENV_CHANGED=0',
        'ADVANCED=0', 'die() { echo "DIE $*" >&2; exit 1; }', 'ok() { :; }; warn() { :; }; log() { :; }',
        'sleep() { :; }; systemctl() { :; }; guard_wait() { :; }', steps,
        f'ensure_python() {{ PYBIN="{py}"; echo ensure_python >> "{log}"; }}',
        *(_func(src, n) for n in ("core_get", "install_role", "is_gateway_role", "bot_tool", "ensure_venv_ready",
                                  "venv_build_next", "venv_switch", "build_venv", "core_first_up", "server_tail",
                                  "cmd_reconfigure")),
        GATE_OFF, "cmd_reconfigure --first-run",
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return r, calls, inst


def test_the_first_server_run_without_the_venv_module_installs_it_and_builds_the_environment(tmp_path):
    r, calls, inst = _first_run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr + "\n".join(calls)
    apt = [c for c in calls if c.startswith("apt-get install")]
    assert apt and "python3.13-venv" in apt[0], calls
    assert calls.index("ensure_python") < calls.index(apt[0]), "модуль ставится раньше, чем найден Python"
    made = [c for c in calls if c.startswith("venv ")]
    assert made and calls.index(apt[0]) < calls.index(made[0]), calls
    assert any(c.startswith("pip ") and "install" in c and str(inst / "requirements.txt") in c for c in calls), calls
    link = inst / "venv"
    assert link.is_symlink() and (link / "bin" / "python").is_file(), "окружение не собрано"
    assert calls.index(made[0]) < calls.index("install_unit"), calls


# ── установщик: шлюз без команды подключения, режимы каталогов ──────────────

_START = "# Установка до 5.0 (код стоит"
_END = '\nif [[ -n "$SRC_ROOT" ]]; then\n    # Сорвалась'


class _Host:
    """Временный корень: каталоги кода, настроек и данных; `ROLE`, `JOIN_TOKEN` — как их
    оставил разбор ключей установщика."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "host"
        self.root.mkdir()
        self.inst, self.etc, self.data = self.root / "opt", self.root / "etc", self.root / "data"
        self.log = tmp_path / "calls.log"

    def tree(self) -> list[tuple[str, int]]:
        return sorted((str(p.relative_to(self.root)), stat.S_IMODE(p.lstat().st_mode)) for p in self.root.rglob("*"))

    def run(self, role: str, token: str, *, answer: str = "", new_ver: str = "5.0.0") -> subprocess.CompletedProcess:
        frag = INSTALLER[INSTALLER.index(_START):INSTALLER.index(_END)].replace("< /dev/tty", "<&3")
        # «${__a,,}» — bash 4+, на машине прогона может стоять 3.2: то же приведение регистра через tr
        frag = frag.replace("${__a,,}", "$(printf '%s' \"$__a\" | tr '[:upper:]' '[:lower:]')")
        assert 'mkdir -p "$INSTALL_DIR" "$ETC_DIR" "$DATA_DIR"' in frag, "создание каталогов не найдено — разбор сломался"
        src_root = self.root.parent / "src"
        (src_root / "awgbot").mkdir(parents=True, exist_ok=True)
        (src_root / "awgbot" / "__version__.py").write_text(f'__version__ = "{new_ver}"\n', encoding="utf-8")
        answers = self.root.parent / "answers"
        answers.write_text(answer + "\n", encoding="utf-8")
        prog = "\n".join([
            "set -euo pipefail",
            f'INSTALL_DIR="{self.inst}"; ETC_DIR="{self.etc}"; DATA_DIR="{self.data}"; SELF_LINK="{self.root}/link"',
            f'ROLE="{role}"; JOIN_TOKEN="{token}"; ASSUME_YES=1; TGZ=""; SRC_ROOT="{src_root}"',
            "c_info=''; c_off=''; c_err=''",
            "log() { printf '[install] %s\\n' \"$*\"; }",
            "die() { printf '[install:ОШИБКА] %s\\n' \"$*\" >&2; exit 1; }",
            f'wipe_previous() {{ echo wipe_previous >> "{self.log}"; }}',
            *(_func(INSTALLER, n) for n in ("gw_join_missing", "ver_of", "ver_lt", "installed_role",
                                             "src_compat_floor", "compat_floor_why")),
            f'exec 3<"{answers}"', frag, "echo LAID_OUT"])
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30,
                              env={"PATH": "/usr/bin:/bin"})

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


def _refused(r: subprocess.CompletedProcess) -> bool:
    return r.returncode != 0 and "[install:ОШИБКА]" in r.stderr and "LAID_OUT" not in r.stdout


def test_a_gateway_without_a_join_command_is_refused_before_anything_is_put_on_the_host(tmp_path):
    host = _Host(tmp_path)
    before = host.tree()
    r = host.run("gateway", "")
    assert _refused(r), r.stdout + r.stderr
    assert host.tree() == before, "отказ оставил на хосте каталоги"


def test_a_remnant_of_a_broken_install_stays_when_a_gateway_is_refused(tmp_path):
    host = _Host(tmp_path)
    (host.inst / "awgbot").mkdir(parents=True)
    (host.inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
    before = host.tree()
    r = host.run("gateway", "")
    assert _refused(r), r.stdout + r.stderr
    assert host.tree() == before, "остаток снесён ради установки, которой не будет"


def test_a_gateway_wipe_from_the_menu_without_a_join_command_is_refused_before_the_wipe(tmp_path):
    """Шлюз без команды подключения после сноса из меню не поставить — снос не начинается:
    подтверждение не спрошено, ни сноса, ни каталогов (снос здесь — журнал)."""
    host = _Host(tmp_path)
    py = host.inst / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\n", encoding="utf-8"); py.chmod(0o755)
    (host.inst / "awgbot").mkdir()
    (host.inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.0"\n', encoding="utf-8")
    put_core_env(host.etc, "gateway")
    before = host.tree()
    r = host.run("gateway", "", answer="2\ny", new_ver="5.0.1")
    assert _refused(r) and r.stderr.count("[install:ОШИБКА]") == 1, r.stdout + r.stderr
    assert host.calls() == [] and host.tree() == before


@pytest.mark.parametrize("role, token", [("server", ""), ("gateway", "AWGJ1.DUMMY")], ids=["server", "gateway-join"])
def test_the_settings_and_data_directories_are_root_only(tmp_path, role, token):
    """Каталог настроек — проход без чтения списка (агент и бот доходят до своих каталогов), данные — root."""
    host = _Host(tmp_path)
    r = host.run(role, token)
    assert r.returncode == 0 and "LAID_OUT" in r.stdout, r.stdout + r.stderr
    assert stat.S_IMODE(host.etc.stat().st_mode) == 0o711
    assert stat.S_IMODE(host.data.stat().st_mode) == 0o700
    assert host.inst.is_dir()
