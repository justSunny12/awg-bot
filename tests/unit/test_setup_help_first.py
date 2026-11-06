"""
`--help` генераторов обвязки — до проверок формы и чтения настроек.

routing-host-setup.sh, routing-link-setup.sh, routing-gw-setup.sh: справку
читают и до установки, и на хосте с испорченными настройками — там она нужнее
всего. Значение не по форме в окружении (тот же отказ кодом 2 без `--help`)
справке не мешает: код 0, текст шапки.

Цена ошибки: администратор, у которого обвязка не встаёт из-за кривого
значения, просит справку и получает тот же отказ — без единого слова о том,
какие значения скрипт ждёт.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.conftest import SH

pytestmark = pytest.mark.unit

INSTALL = Path(__file__).resolve().parents[2] / "install"

# Значение, которое без --help роняет скрипт кодом 2 до любых действий.
BAD = {
    "routing-host-setup.sh": {"CLIENT_SUBNET": "10.8.1.0/24;touch pwn"},
    "routing-link-setup.sh": {"LINK_PORT": "0"},
    "routing-gw-setup.sh": {"UPLINK_IF": "awg0;touch pwn"},
}


def _run(tmp_path: Path, name: str, *args: str) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/bin", "_APP_YAML": str(tmp_path / "app.yaml"), **BAD[name]}
    # настройки «испорчены»: подсеть пользователей не по форме
    (tmp_path / "app.yaml").write_text('network:\n  subnet_cidr: "x;touch pwn"\n', encoding="utf-8")
    return subprocess.run([SH, str(INSTALL / name), *args], capture_output=True, text=True,
                          env=env, cwd=tmp_path, timeout=30)


@pytest.mark.parametrize("name", sorted(BAD))
def test_the_value_is_really_refused_without_help(tmp_path, name):
    """Сверка сценария: без `--help` то же окружение — отказ кодом 2 (иначе
    тест ниже ничего бы не доказывал)."""
    r = _run(tmp_path, name)
    assert r.returncode == 2, f"{name}: код {r.returncode}\n{r.stdout}{r.stderr}"
    assert not list(tmp_path.glob("pwn*"))


@pytest.mark.parametrize("flag", ["--help", "-h"])
@pytest.mark.parametrize("name", sorted(BAD))
def test_help_comes_before_the_checks_and_the_settings(tmp_path, name, flag):
    r = _run(tmp_path, name, flag)
    assert r.returncode == 0, f"{name} {flag}: код {r.returncode}\n{r.stdout}{r.stderr}"
    lines = (INSTALL / name).read_text(encoding="utf-8").splitlines()[1:]
    head = lines[:next(i for i, line in enumerate(lines) if not line.startswith("#"))]
    assert r.stdout.splitlines() == head, f"{name}: не шапка скрипта целиком:\n{r.stdout[:300]}"
    assert r.stderr == "", f"{name}: справка с отказом или предупреждением: {r.stderr}"
    assert not list(tmp_path.glob("pwn*")), "значение исполнилось"
