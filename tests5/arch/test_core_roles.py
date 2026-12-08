"""Роли операций службы хоста сверены с агентом: операция открыта роли, если её зовёт сторона хоста
агента этой роли.

Сторона хоста роли — модули `_host`, которые импортирует сборка роли (`agent/roles/<роль>.py`); их
вызовы — разбором кода: привязка `host.of("модуль", …)` / `host.waiting("модуль", …)` и вызовы через
неё, плюс `job.wait` ядра агента (ожидание заданий, `kernel/host/job.py`). Операции, которых агент
роли не зовёт, названы поимённо с причиной; перечень только сокращается.

Цена ошибки: лишняя операция роли — дыра в правах root (агент шлюза ставит таблицу сервера);
недостающая — агент роли получает `unknown_op` на своём же пути.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from tests5.kit.arch import ROOT

MODULES = sorted(p.parent.name for p in (ROOT / "awgbot" / "core").glob("*/api.py"))

# операции роли, которых агент роли не зовёт: класс `cli` — чтения терминала и скриптов установщика
# (`proto/owners.toml`); «без вызывающего» — роль по ресурсу, пока операция не снята
UNCALLED: dict[str, dict[str, str]] = {
    "server": {
        "fw.drop_live": "без вызывающего: открыта терминалу, но сценарий восстановления зовёт только drop_get и drop_put",
        "dns.intercept_present": "cli: готовность перехвата DNS пользователей",
        "dns.intercept_apply": "без вызывающего: перехват DNS — ресурс сервера",
        "route.ping": "без вызывающего: проба через туннель — ресурс сервера",
        "host.sshd_effective": "без вызывающего: sshd есть на обеих ролях",
    },
    "gateway": {
        "unit.iface_state": "cli: состояние юнита интерфейса из терминала",
        "job.running": "cli: занятость заданий из терминала",
        "host.sshd_effective": "без вызывающего: sshd есть на обеих ролях",
        "net.socket": "без вызывающего: сокет через аплинк — ресурс шлюза",
    },
}
CEILING = 9                  # всего строк в перечне; растёт — только с доводом в самом перечне


def _sides(role: str) -> list[Path]:
    tree = ast.parse((ROOT / "awgbot" / "agent" / "roles" / f"{role}.py").read_text())
    return [ROOT / Path(*n.module.split(".")) / f"{a.name}.py"
            for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module and n.module.endswith("._host")
            for a in n.names]


def _calls(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    bound: dict[str, str] = {}
    for n in ast.walk(tree):
        value = getattr(n, "value", None)
        if (isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(value, ast.Call)
                and isinstance(value.func, ast.Attribute) and value.func.attr in ("of", "waiting")
                and value.args and isinstance(value.args[0], ast.Constant)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                name = t.attr if isinstance(t, ast.Attribute) else t.id if isinstance(t, ast.Name) else None
                if name is not None:
                    bound[name] = str(value.args[0].value)
    out: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            v = n.func.value
            key = v.attr if isinstance(v, ast.Attribute) else v.id if isinstance(v, ast.Name) else None
            if key in bound:
                out.add(f"{bound[key]}.{n.func.attr}")
    return out


def _called(role: str) -> set[str]:
    sides = _sides(role)
    assert sides, f"у сборки роли {role} не найдено сторон хоста — разбор устарел"
    return set().union(*(_calls(p) for p in sides)) | {"job.wait"}


def _served(role: str) -> set[str]:
    return {f"{m}.{op}" for m in MODULES for op in importlib.import_module(f"awgbot.core.{m}.api").SERVED[role]}


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_operations_of_a_role_are_those_its_agent_calls(role):
    called, served, uncalled = _called(role), _served(role), set(UNCALLED[role])
    assert called - served == set(), "агент роли зовёт операции, которых у службы хоста роли нет"
    assert served - uncalled - called == set(), "операции роли, которых агент роли не зовёт и которых нет в перечне"
    assert uncalled & called == set(), "операция из перечня «не зовёт» теперь зовётся — строку снять"
    assert uncalled <= served


def test_the_uncalled_list_only_shrinks():
    assert sum(len(v) for v in UNCALLED.values()) <= CEILING
