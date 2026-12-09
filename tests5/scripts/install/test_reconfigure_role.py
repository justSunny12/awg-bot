"""`awg-bot reconfigure` и его роль (awg-bot.sh `cmd_reconfigure`): без `--role` — та, что у
установки (`AWG_CORE_ROLE` в core.env), установки нет — сервер AWG; названная — только `server`
или `gateway`, и при перенастройке — только та, что у установки.

Ветка исполняется под bash с подставными шагами: каждый шаг пишет своё имя в журнал, запись
роли — со словом роли; по журналу видно, какая ветка пошла и что успело случиться.

Цена ошибки: без ключа на шлюзе запускался бы мастер сервера AWG — он спрашивал адрес и порт
сервера и записывал настройки сервера на шлюз; названная не та роль переписала бы её в core.env
(сервер AWG стал бы шлюзом); шлюз без команды подключения, начавший ставить ядро и пакеты,
оставлял бы хост полуустановленным.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import etc_globals, flat, put_core_env
from tests5.scripts._parts import GATE_OFF, STUBS, _func

pytestmark = pytest.mark.unit

SERVER_STEPS = ("configure_topology", "configure_topology_auto", "ensure_awg_server", "ensure_resolver", "ensure_ping",
                "bot_step", "admin_first_code", "print_map", "server_tail")
QUIET = ("warn", "log", "sleep", "systemctl", "require_root")
TOKEN = "AWGJ1.DUMMY"


class _Install:
    """Установка во временном каталоге: `role` — роль в core.env (None — файла нет);
    `installed` — стоит ли окружение Python."""

    def __init__(self, tmp_path: Path, role: str | None, *, installed: bool = True) -> None:
        self.tmp = tmp_path
        self.inst = tmp_path / "opt"
        (self.inst / "awgbot").mkdir(parents=True)
        (self.inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
        if installed:
            (self.inst / "venv" / "bin").mkdir(parents=True)
            py = self.inst / "venv" / "bin" / "python"
            py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            py.chmod(0o755)
        self.log = tmp_path / "steps.log"
        self.env = put_core_env(tmp_path / "etc", role) if role is not None else tmp_path / "etc" / "core" / "core.env"

    def run(self, *args: str, token: str = "") -> subprocess.CompletedProcess:
        src = flat()
        logged = [n for n in (*STUBS, *SERVER_STEPS, "build_venv", "agent_ready",
                              "agent_mark_put", "join_step") if n not in QUIET and n != "core_env_seed"]
        stubs = "".join(f"{n}() {{ :; }}\n" for n in QUIET)
        steps = "".join(f'{n}() {{ echo "{n}" >> "{self.log}"; }}\n' for n in dict.fromkeys(logged))
        steps += f'core_env_seed() {{ echo "core_env_seed $1" >> "{self.log}"; }}\n'
        steps += f'core_first_up() {{ echo core_first_up >> "{self.log}"; CORE_UP=active; }}\n'
        steps += f'cli_tool() {{ echo "cli_tool $*" >> "{self.log}"; }}\n'
        prog = ("set -euo pipefail\n"
                f'INSTALL_DIR="{self.inst}"; {etc_globals(self.tmp, etc=self.tmp / "etc")}\n'
                f'DATA_DIR="{self.tmp / "data"}"; SERVICE=awg-bot; CORE_SERVICE=awg-core; GW_JOIN=""; CORE_ENV_CHANGED=0\n'
                'ADVANCED=0\ndie() { echo "DIE $*" >&2; exit 1; }\nok() { echo "OK $*"; }\n' + stubs + steps
                + "\n".join(_func(src, n) for n in ("core_get", "install_role", "is_gateway_role", "require_installed",
                                                     "cmd_reconfigure"))
                + "\n" + GATE_OFF + "\ncmd_reconfigure " + " ".join(args) + "\n")
        env = {"PATH": "/usr/bin:/bin"}
        if token:
            env["AWG_JOIN_TOKEN"] = token
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20, env=env)

    def steps(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def settings(self) -> bytes | None:
        return self.env.read_bytes() if self.env.exists() else None


def _branch(steps: list[str]) -> str:
    server = any(s in SERVER_STEPS for s in steps)
    gateway = "core_env_seed gateway" in steps
    assert server != gateway, f"ветка не определилась: {steps}"
    return "server" if server else "gateway"


def test_a_gateway_install_without_the_key_is_reconfigured_as_a_gateway(tmp_path):
    inst = _Install(tmp_path, "gateway")
    r = inst.run()
    assert r.returncode == 0, r.stdout + r.stderr
    steps = inst.steps()
    assert _branch(steps) == "gateway"
    assert not any(s in SERVER_STEPS for s in steps), "мастер сервера AWG на шлюзе не идёт"
    assert steps.index("core_env_seed gateway") < steps.index("install_unit"), "юнит записан раньше роли"


def test_a_gateway_reconfigure_needs_the_installation_and_asks_the_agent_about_the_admin_last(tmp_path):
    """Признака «подключён» в базе больше не читают: роль шлюза и есть «пришёл командой»; подключён ли он —
    чтение `status --joined` (там `identity.admin`) после частей и запуска агента."""
    inst = _Install(tmp_path, "gateway")
    assert inst.run().returncode == 0
    steps = inst.steps()
    assert steps[-1] == "cli_tool status --joined" and steps.index("agent_up") < steps.index("agent_ready"), steps
    assert "join_step" not in steps and "agent_mark_put" not in steps, "перенастройка не подключает и не метит"


def test_a_gateway_reconfigure_without_the_installation_is_refused(tmp_path):
    inst = _Install(tmp_path, "gateway", installed=False)
    r = inst.run()
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == [], inst.steps()


@pytest.mark.parametrize("role", ["server", None], ids=["server", "no-settings"])
def test_a_server_install_or_no_install_without_the_key_stays_a_server(tmp_path, role):
    inst = _Install(tmp_path, role)
    r = inst.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == "server" and "core_env_seed server" in inst.steps(), inst.steps()


@pytest.mark.parametrize("named, role", [("gateway", "server"), ("server", "gateway")],
                         ids=["gateway-on-server", "server-on-gateway"])
def test_a_named_role_apart_from_the_installed_one_is_refused_before_any_step(tmp_path, named, role):
    inst = _Install(tmp_path, role)
    before = inst.settings()
    r = inst.run("--role", named)
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == [], inst.steps()
    assert inst.settings() == before, "core.env тронут"


@pytest.mark.parametrize("named, role", [("gateway", "server"), ("server", "gateway")],
                         ids=["gateway-on-server", "server-on-gateway"])
def test_the_two_role_refusals_say_different_things(tmp_path, named, role):
    other = tmp_path / "other"; other.mkdir()
    one = _Install(tmp_path, role).run("--role", named).stderr
    two = _Install(other, named).run("--role", role).stderr
    assert one and two and one != two


@pytest.mark.parametrize("named", ["gateway", "server"])
def test_a_named_role_equal_to_the_installed_one_is_taken(tmp_path, named):
    inst = _Install(tmp_path, named)
    r = inst.run("--role", named)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == named


def test_without_a_role_in_the_settings_a_named_role_is_taken_as_named(tmp_path):
    inst = _Install(tmp_path, None)
    r = inst.run("--role", "gateway")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == "gateway"


@pytest.mark.parametrize("named", ["client", "relay"], ids=["old-word", "other-word"])
def test_a_role_out_of_the_list_is_refused_before_any_step(tmp_path, named):
    inst = _Install(tmp_path, "server")
    r = inst.run("--role", named)
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == []


@pytest.mark.parametrize("installed", [False, True], ids=["no-agent", "agent-stands"])
def test_a_gateway_without_a_join_is_refused_before_anything_is_installed(tmp_path, installed):
    """Первый прогон шлюза без команды подключения — отказ раньше любого шага: ни ядра, ни пакетов,
    ни окружения, ни core.env, ни юнитов."""
    inst = _Install(tmp_path, None, installed=installed)
    r = inst.run("--first-run", "--role", "gateway")
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == [], inst.steps()
    assert not (tmp_path / "etc" / "core" / "core.env").exists()


@pytest.mark.parametrize("how", ["env", "argv"])
def test_a_join_without_the_first_run_is_refused_before_any_step(tmp_path, how):
    """Подключение заново — командой подключения целиком (установщик), а не перенастройкой."""
    inst = _Install(tmp_path, "gateway")
    before = inst.settings()
    r = inst.run("--join", token=TOKEN) if how == "env" else inst.run("--join", TOKEN)
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == [] and inst.settings() == before, inst.steps()
