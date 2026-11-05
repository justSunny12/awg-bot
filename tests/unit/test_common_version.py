"""Номер версии для частей (common/version.py) и запуск части отдельным
процессом (`python -m awgbot <часть>`).

Цена ошибки: разбор номера, разошедшийся с разбором обновлений, — часть,
считающая хотфикс базовой версией, и сверка версий, пропускающая не ту
поставку; запуск части, который читает окружение прежнего процесса и падает
трассой, — юнит, который systemd перезапускает по кругу с непонятным журналом.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from awgbot.common import version
from awgbot.infra.updates.model import parse_version

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

CASES = [
    ("v1.2.3", (1, 2, 3)), ("1.2.3", (1, 2, 3)), ("v1.10.0", (1, 10, 0)), ("v1.2.0.3", (1, 2, 0, 3)),
    ("  4.2.0\n", (4, 2, 0)), ("latest", None), ("v1.2", None), ("1.2.3.4.5", None), ("v1.2.3-rc1", None),
    ("", None), ("V1.2.3", None),
]


@pytest.mark.parametrize("tag,want", CASES)
def test_parse(tag, want):
    assert version.parse(tag) == want


@pytest.mark.parametrize("tag,want", CASES)
def test_updates_parse_version_is_the_same(tag, want):
    """Разбор обновлений и разбор частей — один и тот же."""
    assert parse_version(tag) == version.parse(tag) == want


def test_hotfix_orders_between_releases():
    assert version.parse("1.2.0") < version.parse("1.2.0.3") < version.parse("1.2.1")
    assert version.parse("1.2.0") != version.parse("1.2.0.0"), "хотфикс 0 слился с базовой версией"


def test_current_is_parseable():
    assert version.parse(version.current()) is not None


@pytest.mark.parametrize("part", ["core", "agent", "bot"])
def test_part_launch_refuses_with_code_2_without_traceback(part, tmp_path):
    """Часть отдельным процессом пока не запускается: код 2 и одна строка, даже
    при негодном окружении прежнего процесса — его конфигурация не читается."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("AWG_BOT_")}
    env.update(ADMIN_ID="x", AWG_BOT_CONF_DIR=str(tmp_path / "нет"), AWG_BOT_DATA_DIR=str(tmp_path / "нет-данных"),
               AWG_BOT_ENV=str(tmp_path / "нет.env"), PYTHONPATH=str(ROOT))
    out = subprocess.run([sys.executable, "-m", "awgbot", part], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 2, out.stderr
    assert "Traceback" not in out.stderr, out.stderr
    assert part in out.stderr
