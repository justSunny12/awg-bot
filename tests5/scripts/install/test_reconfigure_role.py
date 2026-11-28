"""`awg-bot reconfigure` и его роль (awg-bot.sh `cmd_reconfigure`): без `--role` — та, что у
установки (`AWG_CORE_ROLE` в core.env), установки нет — сервер AWG; названная — как названа,
только `server` или `gateway`.

Ветка исполняется под bash с подставными шагами: каждый шаг пишет своё имя в журнал, запись
роли — со словом роли; по журналу видно, какая ветка пошла и что успело случиться.

Цена ошибки: без ключа на шлюзе запускался бы мастер сервера AWG — он спрашивал адрес и порт
сервера и записывал настройки сервера на шлюз; шлюз без команды подключения, начавший ставить
ядро и пакеты, оставлял бы хост полуустановленным.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import etc_globals, flat, put_core_env
from tests5.scripts._parts import STUBS, _func
from tools import gwjoined

pytestmark = pytest.mark.unit

SERVER_STEPS = ("require_installed", "configure_topology", "configure_topology_auto", "ensure_awg_server",
                "ensure_resolver", "ensure_ping", "bot_step", "admin_first_code", "print_map")
QUIET = ("warn", "log", "sleep", "systemctl", "require_root")


class _Install:
    """Установка во временном каталоге: `role` — роль в core.env (None — файла нет);
    `joined` — ответ tools.gwjoined (None — окружения Python нет)."""

    def __init__(self, tmp_path: Path, role: str | None, *, joined: int | None = gwjoined.RC_JOINED) -> None:
        self.tmp = tmp_path
        self.inst = tmp_path / "opt"
        (self.inst / "awgbot").mkdir(parents=True)
        (self.inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
        if joined is not None:
            (self.inst / "venv" / "bin").mkdir(parents=True)
            py = self.inst / "venv" / "bin" / "python"
            py.write_text(f"#!/bin/sh\nexit {joined}\n", encoding="utf-8")
            py.chmod(0o755)
        self.log = tmp_path / "steps.log"
        if role is not None:
            put_core_env(tmp_path / "etc", role)

    def run(self, *args: str) -> subprocess.CompletedProcess:
        src = flat()
        logged = [n for n in (*STUBS, *SERVER_STEPS, "build_venv") if n not in QUIET and n != "core_env_seed"]
        stubs = "".join(f"{n}() {{ :; }}\n" for n in QUIET)
        steps = "".join(f'{n}() {{ echo "{n}" >> "{self.log}"; }}\n' for n in dict.fromkeys(logged))
        steps += f'core_env_seed() {{ echo "core_env_seed $1" >> "{self.log}"; }}\n'
        prog = ("set -euo pipefail\n"
                f'INSTALL_DIR="{self.inst}"; {etc_globals(self.tmp, etc=self.tmp / "etc")}\n'
                f'DATA_DIR="{self.tmp / "data"}"; SERVICE=awg-bot; CORE_SERVICE=awg-core; GW_JOIN=""; CORE_ENV_CHANGED=0\n'
                'ADVANCED=0\ndie() { echo "DIE $*" >&2; exit 1; }\nok() { echo "OK $*"; }\n' + stubs + steps
                + "\n".join(_func(src, n) for n in ("core_get", "install_role", "is_gateway_role",
                                                     "part_owner", "part_run", "bot_tool", "agent_tool",
                                                     "cmd_reconfigure"))
                + "\ncmd_reconfigure " + " ".join(args) + "\n")
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20,
                              env={"PATH": "/usr/bin:/bin"})

    def steps(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


def _branch(steps: list[str]) -> str:
    server = any(s in SERVER_STEPS for s in steps)
    gateway = "core_env_seed gateway" in steps
    assert server != gateway, f"ветка не определилась: {steps}"
    return "server" if server else "gateway"


def test_a_gateway_install_without_the_key_is_reconfigured_as_a_gateway(tmp_path):
    inst = _Install(tmp_path, "gateway")
    r = inst.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == "gateway"
    assert not any(s in SERVER_STEPS for s in inst.steps()), "мастер сервера AWG на шлюзе не идёт"
    steps = inst.steps()
    assert steps.index("core_env_seed gateway") < steps.index("install_unit"), "юнит записан раньше роли"


@pytest.mark.parametrize("role", ["server", None], ids=["server", "no-settings"])
def test_a_server_install_or_no_install_without_the_key_stays_a_server(tmp_path, role):
    inst = _Install(tmp_path, role)
    r = inst.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == "server" and "core_env_seed server" in inst.steps(), inst.steps()


@pytest.mark.parametrize("named, role", [("gateway", "server"), ("server", "gateway")],
                         ids=["gateway-on-server", "server-on-gateway"])
def test_a_named_role_is_taken_as_named(tmp_path, named, role):
    inst = _Install(tmp_path, role)
    r = inst.run("--role", named)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == named


@pytest.mark.parametrize("named", ["client", "relay"], ids=["old-word", "other-word"])
def test_a_role_out_of_the_list_is_refused_before_any_step(tmp_path, named):
    inst = _Install(tmp_path, "server")
    r = inst.run("--role", named)
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == []


@pytest.mark.parametrize("joined", [None, gwjoined.RC_NOT, gwjoined.RC_UNKNOWN], ids=["no-agent", "not-joined", "unknown"])
def test_a_gateway_without_a_join_is_refused_before_anything_is_installed(tmp_path, joined):
    """Шлюз без команды подключения (агента нет или он не подключён) и шлюз, о котором не
    узнать, — отказ раньше любого шага: ни ядра, ни пакетов, ни окружения, ни core.env, ни юнитов."""
    inst = _Install(tmp_path, None, joined=joined)
    r = inst.run("--first-run", "--role", "gateway")
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == [], inst.steps()
    assert not (tmp_path / "etc" / "core" / "core.env").exists()
