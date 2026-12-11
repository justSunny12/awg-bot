"""
Общее для test_gw_setup_script_*.py — проверок routing-gw-setup.sh, обвязки
шлюза: путь к скрипту, фикстура его текста, прогон куска под sh, say/run.

Шлюз стоит в чужом доме, за NAT, и попасть на него сложнее, чем на ВПС. Его
отказы видны только со стороны сервера и выглядят одинаково — «интернета за
шлюзом нет», — поэтому цена молчаливой поломки здесь особенно высока.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests5.core.fw._nftscript import run
from tests5.kit.shcases.gw import GWE, HC, HOST, IN, UNIT_ENV, link_conf, uplink_conf
from tests5.kit.shell import SH
from tests5.kit.shkit import Case, rule, run_case


SCRIPT = Path(__file__).resolve().parents[3] / "install" / "routing-gw-setup.sh"


def _sh(prog: str, *, path: str = "/usr/bin:/bin") -> subprocess.CompletedProcess:
    return subprocess.run([SH, "-c", prog], capture_output=True, text=True,
                          env={"PATH": path})


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _helpers(script: str) -> str:
    """say, step, show, run_t и run — как в скрипте: run печатает и исполняет команду по аргументам."""
    start = script.index("\nsay()  {") + 1
    return script[start:script.index("\n}\n", script.index("\nrun()  {", start)) + 3]


def guard_template_sets(text: str | None = None) -> set[str]:
    """Имена наборов шаблона таблицы защиты шлюза — как их пишет сам скрипт (текст heredoc `GUARDEOF`)."""
    text = SCRIPT.read_text(encoding="utf-8") if text is None else text
    start = text.index("#!/usr/sbin/nft -f\n# awg-bot (шлюз)")
    end = text.index('} > "$GUARD_FILE.tmp"', start)
    return set(re.findall(r"^\s*set ([A-Za-z0-9_]+) \{$", text[start:end], re.M))


ROUTES6 = ("2001:db8:1::/64 proto ra metric 100 expires 3600sec pref medium\n"
           "fe80::/64 proto kernel metric 256 pref medium\n"
           "default via fe80::1 proto ra metric 100 pref medium\n")
GUARD = "inet awg_gw_guard"


def guard_render(tmp_path: Path, ssh_filter: str) -> str:
    """Таблица защиты полного прогона `--apply`: порт 2222, список входа с туннельным адресом и именем
    (адрес имени — туннельный), сегмент IPv6 `ROUTES6` на eth0."""
    fw_env = (f"SSH_PORT=2222\nSSH_FILTER={ssh_filter}\nSSH_ALLOW='203.0.113.0/24 10.8.1.7 phone.example.org'\n"
              "SSH_ALLOW_RESOLVED='10.8.1.9'\n")
    seed = {IN: link_conf(), f"{HC}/awg0.conf": (uplink_conf(), 0o600), f"{GWE}/firewall.env": fw_env}
    snap = run_case(Case("routing-gw-setup.sh", "guard-sets", ("--apply", IN), env=UNIT_ENV, seed=seed,
                         links=("awg0", "awglink", "eth0"),
                         rules=(rule("ip -o -6 route show dev eth0", out=ROUTES6), *HOST)), tmp_path / "sh")
    assert snap["rc"] == 0, snap["stdout"] + snap["stderr"]
    root = Path(os.path.realpath(tmp_path / "sh")) / "fs"
    return (root / GWE.lstrip("/") / "guard.nft").read_text("utf-8")


def guard_model(text: str) -> dict[str, Any]:
    """Таблица, как её принял бы nft (подставное ядро: тип, семейство, пересечения интервалов, ссылки)."""
    world = run({"tables": {}, "loads": [], "commands": [], "fail": [], "handle": 1}, text)
    table: dict[str, Any] = world["tables"][GUARD]
    return table


def render_uplink(conf: str, *, table: str = "100", mark: str = "0x1") -> str:
    """Конфиг аплинка, как его кладёт обвязка: строки политики дописывает настоящий uplink_render скрипта."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\nuplink_render() {") + 1
    fn = text[start:text.index("\n}\n", start) + 3]
    prog = fn + f'TG_MARK="{mark}"; UPLINK_TABLE="{table}"\nuplink_render /dev/stdin /dev/stdout\n'
    r = subprocess.run([SH, "-c", prog], input=conf, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and r.stdout != conf, r.stderr
    return r.stdout
