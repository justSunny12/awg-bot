"""
Общее для test_gw_setup_script_*.py — проверок routing-gw-setup.sh, обвязки
шлюза: путь к скрипту, фикстура его текста, прогон куска под sh, say/run.

Шлюз стоит в чужом доме, за NAT, и попасть на него сложнее, чем на ВПС. Его
отказы видны только со стороны сервера и выглядят одинаково — «интернета за
шлюзом нет», — поэтому цена молчаливой поломки здесь особенно высока.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests5.kit.shell import SH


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


def render_uplink(conf: str, *, table: str = "100", mark: str = "0x1") -> str:
    """Конфиг аплинка, как его кладёт обвязка: строки политики дописывает настоящий uplink_render скрипта."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\nuplink_render() {") + 1
    fn = text[start:text.index("\n}\n", start) + 3]
    prog = fn + f'TG_MARK="{mark}"; UPLINK_TABLE="{table}"\nuplink_render /dev/stdin /dev/stdout\n'
    r = subprocess.run([SH, "-c", prog], input=conf, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and r.stdout != conf, r.stderr
    return r.stdout
