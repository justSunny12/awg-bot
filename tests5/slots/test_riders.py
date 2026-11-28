"""Порт `slots.Rider`: вид слов (`family`) — только на чтение, оба исполнения подходят порту строгой проверкой типов.

Цена ошибки: порт требует изменяемый атрибут, исполнение `updates` держит вид неизменяемым — перечень исполнений в
сборке роли не проходит строгий mypy, хотя во время работы вид только читается.
"""
from __future__ import annotations

import subprocess
import sys

from awgbot.agent.backups import serves as backups_serves
from awgbot.agent.updates import serves as updates_serves
from tests5.kit.arch import ROOT

PROBE = '''from awgbot.agent.backups import serves as backups_serves
from awgbot.agent.slots import needs as slots_needs
from awgbot.agent.updates import serves as updates_serves


def riders(u: updates_serves.Rider, b: backups_serves.Rider) -> tuple[slots_needs.Rider, ...]:
    return (u, b)
'''


def test_each_executor_carries_its_own_family():
    assert (updates_serves.Rider.family, backups_serves.Rider.family) == ("upd", "restore")


def test_both_executors_fit_the_port_under_strict_mypy(tmp_path):
    probe = tmp_path / "probe_riders.py"
    probe.write_text(PROBE)
    r = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(ROOT / "mypy.ini"), "--strict", "--follow-imports=silent",
         "--cache-dir", str(tmp_path / "mypy"), str(probe)],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
