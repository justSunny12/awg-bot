"""`awg-bot reconfigure` без `--role` (awg-bot.sh `cmd_reconfigure`): роль — та, что у установки.

Ветка исполняется под bash с подставными шагами: шаги сервера AWG (мастер топологии) и шаги
шлюза пишут своё имя в журнал, по журналу видно, какая ветка пошла.

Цена ошибки: без ключа на шлюзе запускался мастер сервера AWG — он спрашивал адрес и порт
сервера и записывал настройки сервера в app.yaml шлюза; команда без ключа — та, что названа
человеку в подсказках и в документации.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.botscript import flat
from tests.unit.test_gw_nobot_reconfigure import STUBS, _func
from tools import gwjoined

pytestmark = pytest.mark.unit

SERVER_STEPS = ("require_installed", "configure_topology", "configure_topology_auto", "ensure_awg_server",
                "ensure_resolver", "ensure_ping", "optional_steps", "print_map", "cmd_first_device")
GW_STEPS = ("configure_gateway",)
COMMON = ("build_venv", "setup_secrets", "validate_config")


class _Install:
    """Установка во временном каталоге: `app` — содержимое app.yaml (None — файла нет)."""

    def __init__(self, tmp_path: Path, app: str | None) -> None:
        self.tmp = tmp_path
        self.inst = tmp_path / "opt"
        (self.inst / "awgbot").mkdir(parents=True)
        (self.inst / "awgbot" / "__main__.py").write_text("# main\n", encoding="utf-8")
        (self.inst / "venv" / "bin").mkdir(parents=True)
        py = self.inst / "venv" / "bin" / "python"
        py.write_text(f"#!/bin/sh\nexit {gwjoined.RC_JOINED}\n", encoding="utf-8")
        py.chmod(0o755)
        self.log = tmp_path / "steps.log"
        self.conf = tmp_path / "etc" / "conf"
        self.conf.mkdir(parents=True)
        if app is not None:
            (self.conf / "app.yaml").write_text(app, encoding="utf-8")
        (tmp_path / "etc" / "env").write_text("", encoding="utf-8")

    def run(self, *args: str) -> subprocess.CompletedProcess:
        src = flat()
        logged = SERVER_STEPS + GW_STEPS + COMMON
        stubs = "".join(f"{n}() {{ :; }}\n" for n in STUBS if n not in logged)
        steps = "".join(f'{n}() {{ echo "{n}" >> "{self.log}"; }}\n' for n in logged)
        prog = ("set -euo pipefail\n"
                f'INSTALL_DIR="{self.inst}"; ETC_DIR="{self.tmp / "etc"}"; CONF_DIR="{self.conf}"\n'
                f'ENV_FILE="{self.tmp / "etc" / "env"}"; DATA_DIR="{self.tmp / "data"}"; SERVICE=awg-bot; GW_JOIN=""\n'
                'ADVANCED=0\ndie() { echo "DIE $*" >&2; exit 1; }\nok() { echo "OK $*"; }\n' + stubs + steps
                + "\n".join(_func(src, n) for n in ("env_get", "yaml_get", "install_role", "is_gateway_role",
                                                     "bot_tool", "cmd_reconfigure"))
                + "\ncmd_reconfigure " + " ".join(args) + "\n")
        return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20,
                              env={"PATH": "/usr/bin:/bin"})

    def steps(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []


def _branch(steps: list[str]) -> str:
    server = any(s in SERVER_STEPS for s in steps)
    gateway = any(s in GW_STEPS for s in steps)
    assert server != gateway, f"ветка не определилась: {steps}"
    return "client" if server else "gateway"


def test_a_gateway_install_without_the_key_is_reconfigured_as_a_gateway(tmp_path):
    inst = _Install(tmp_path, 'role: "gateway"\n')
    r = inst.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == "gateway"
    assert not any(s in SERVER_STEPS for s in inst.steps()), "мастер сервера AWG на шлюзе не идёт"


@pytest.mark.parametrize("app", ["# role: \"gateway\"\nawg_interface: awg0\n", None], ids=["server", "no-settings"])
def test_a_server_install_or_no_install_without_the_key_stays_a_server(tmp_path, app):
    inst = _Install(tmp_path, app)
    r = inst.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == "client"


@pytest.mark.parametrize("named, app", [("gateway", "awg_interface: awg0\n"), ("client", 'role: "gateway"\n')],
                         ids=["gateway-on-server", "client-on-gateway"])
def test_a_named_role_is_taken_as_named(tmp_path, named, app):
    inst = _Install(tmp_path, app)
    r = inst.run("--role", named)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _branch(inst.steps()) == named


def test_a_role_out_of_the_list_is_refused_before_any_step(tmp_path):
    inst = _Install(tmp_path, 'role: "relay"\n')
    r = inst.run()
    assert r.returncode != 0 and "DIE" in r.stderr, r.stdout + r.stderr
    assert inst.steps() == []
