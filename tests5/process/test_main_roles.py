"""Вход процесса агента берёт сборку своей роли и только её: модули сервера на шлюзе не загружаются.

Цена ошибки: шлюз при каждом старте грузит весь код сервера — лишняя память и время, и отказ импорта модуля
сервера роняет вход шлюза, которому этот модуль не нужен.

Проверка — отдельным интерпретатором `-I`: в процессе тестов модули обеих ролей уже загружены соседними тестами.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# договорная часть модуля: её берут перечни ролей (`roles.defs`) у всех модулей, обеих ролей
CONTRACT = ("api", "model", "events", "store")

PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from awgbot.agent import main, roles
build = main._builder(sys.argv[2])
own = set(roles.ORDER[sys.argv[2]])
others = sorted({"awgbot.agent." + n for r in roles.ORDER.values() for n in r if n not in own})
print(json.dumps({"name": build.__module__ + "." + build.__name__, "others": others,
                  "loaded": sorted(sys.modules)}))
"""


def _entry(role: str) -> dict:
    got = subprocess.run([sys.executable, "-I", "-c", PROBE, str(ROOT), role], capture_output=True, text=True,
                         timeout=60, check=True)
    return json.loads(got.stdout)


def _beyond_contract(seen: dict) -> list[str]:
    """Загруженные модули пакетов чужой роли сверх договорной части (`api`, `model`, `events`, `store*`)."""
    out = []
    for pkg in seen["others"]:
        for name in seen["loaded"]:
            if not name.startswith(pkg + "."):
                continue
            part = name[len(pkg) + 1:].split(".")[0]
            if part not in CONTRACT:
                out.append(name)
    return out


def test_the_gateway_entry_loads_only_the_contract_part_of_server_modules():
    seen = _entry("gateway")
    assert seen["name"] == "awgbot.agent.roles.gateway.gateway"
    assert "awgbot.agent.roles.server" not in seen["loaded"], "вход шлюза загрузил сборку сервера"
    assert "awgbot.agent.routing" in seen["others"], "перечень модулей только сервера пуст — проверка ни о чём"
    assert _beyond_contract(seen) == [], "вход шлюза загрузил модули сервера сверх договорной части"


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_each_role_gets_its_own_assembly(role):
    seen = _entry(role)
    assert seen["name"] == f"awgbot.agent.roles.{role}.{role}"
    assert f"awgbot.agent.roles.{role}" in seen["loaded"]
