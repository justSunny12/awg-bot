"""Сторожа-потолки: сборка агента только собирает, а прежние слои не лезут внутрь модулей.

- Сборка без правил. Файлы сборки (`awgbot/agent/server.py`, `gwserver.py`) раздают модулям
  ядро, часы и соседей — им одним разрешено импортировать исполнение модулей. Правило области,
  записанное в сборке, не принадлежит ни одному модулю и ни одним договором не названо. Признаки
  правила, которые считает сторож: `try` (сборка решает, что делать с отказом), сравнение со
  строковым литералом (ветвление по значению области), `sorted`/`.sort` (порядок — правило),
  `lambda` (тело, вписанное на месте вместо операции модуля). Потолки — по файлу и признаку.
- Прежние слои внутрь агента. Импорт из `awgbot/infra/**`, `awgbot/util/**`,
  `awgbot/runtime/**` внутренностей агента — всего, кроме договора модуля (`api`/`model`).
  Ядро агента (`awgbot.agent.kernel`) и переходные плоские файлы (`models`, `enums`,
  `access_cache`) — не модули и не считаются; `domain` не считается — это переходники
  прежних путей, их снимают целиком. Закрытый перечень «файл → что» —
  `tests/fixtures/arch_down_legacy_into_agent.txt`.

Цена ошибки: правило в сборке не увидит ни тест модуля, ни тот, кто модуль заменяет, —
порядок или ветка тихо расходятся с договором; слой, взявший внутренности модуля, не даёт их
менять — правка «внутри модуля» ломает файервол или планировщик на хосте. Всё только убывает.
"""
from __future__ import annotations

import ast
from typing import Mapping

import pytest

from tests.archkit import (AGENT_FLAT, ROOT, Place, _call_name, closed_list_problems, is_agent_contract, planted,
                           product_trees, tree_imports)

pytestmark = pytest.mark.unit

ASSEMBLY = ("awgbot/agent/server.py", "awgbot/agent/gwserver.py")
LAYERS = ("awgbot/infra/", "awgbot/util/", "awgbot/runtime/")
INTO_LIST = ROOT / "tests" / "fixtures" / "arch_down_legacy_into_agent.txt"

# признаков правила в файлах сборки — только вниз
RULES = {"awgbot/agent/server.py": {"try": 5, "строка": 6, "sort": 1, "lambda": 13},
         "awgbot/agent/gwserver.py": {"lambda": 2}}
INTO_CEILING = 76                                       # строк «файл → что» — только вниз


def _is_text(node: ast.expr) -> bool:
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return bool(node.elts) and all(_is_text(e) for e in node.elts)
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def assembly_rules(trees: Mapping[str, ast.Module], files: tuple[str, ...] = ASSEMBLY) -> list[Place]:
    """Признаки правила в файлах сборки; «что» места — `try`, `строка`, `sort`, `lambda`."""
    out = []
    for rel in files:
        for node in ast.walk(trees[rel]) if rel in trees else ():
            kind = None
            if isinstance(node, (ast.Try, ast.TryStar)):
                kind = "try"
            elif isinstance(node, ast.Lambda):
                kind = "lambda"
            elif isinstance(node, ast.Call) and _call_name(node) in ("sorted", "sort"):
                kind = "sort"
            elif isinstance(node, ast.Compare) and any(_is_text(x) for x in (node.left, *node.comparators)):
                kind = "строка"
            if kind is not None:
                out.append(Place(rel, node.lineno, kind))
    return out


def rule_problems(places: list[Place], ceilings: Mapping[str, Mapping[str, int]]) -> tuple[list[str], list[str]]:
    """(выросло, можно опустить) — по файлу и признаку."""
    now: dict[tuple[str, str], list[int]] = {}
    for p in places:
        now.setdefault((p.file, p.what), []).append(p.line)
    was = {(f, k): n for f, kinds in ceilings.items() for k, n in kinds.items()}
    grown = [f"{f}: «{k}» стало {len(ls)} при потолке {was.get((f, k), 0)} — строки {', '.join(map(str, sorted(ls)))}"
             for (f, k), ls in sorted(now.items()) if len(ls) > was.get((f, k), 0)]
    slack = [f"{f}: «{k}» стало меньше — опусти потолок до {len(now.get((f, k), ()))} (записано {n})"
             for (f, k), n in sorted(was.items()) if len(now.get((f, k), ())) < n]
    return grown, slack


def legacy_into_agent(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Импорты из `infra`, `util`, `runtime` внутренностей агента мимо договора модуля."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(LAYERS):
            continue
        for imp in tree_imports(rel, tree, trees):
            bits = imp.target.split(".")
            if bits[:2] != ["awgbot", "agent"] or len(bits) < 3 or bits[2] == "kernel" or bits[2] in AGENT_FLAT:
                continue
            if not is_agent_contract(imp.target):
                out.append(Place(rel, imp.line, imp.target))
    return out


def arrows(places: list[Place]) -> set[str]:
    return {f"{p.file} → {p.what}" for p in places}


# ── потолки ─────────────────────────────────────────────────────────────────

def test_rules_written_in_the_assembly_only_go_down():
    grown, slack = rule_problems(assembly_rules(product_trees()), RULES)
    assert not grown, ("в сборке агента прибавилось правило области — сборка только раздаёт модулям соседей, "
                       "правило живёт в модуле под его договором:\n  " + "\n  ".join(grown))
    assert not slack, "\n".join(slack)


def test_legacy_layers_reaching_into_agent_modules_are_a_closed_list():
    grown, gone = closed_list_problems(arrows(legacy_into_agent(product_trees())), INTO_LIST, INTO_CEILING)
    assert not grown, ("слой `infra`/`util`/`runtime` берёт внутренности модуля агента — от модуля только "
                       "`api` и `model` («файл → что»):\n" + grown)
    assert not gone, gone


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_planted_rules_in_the_assembly():
    trees = planted(
        awgbot__agent__server="class Agent:\n    def __init__(self, kernel, role, slots):\n"
                              "        try:\n            self.x = X(kernel)\n"
                              "        except ValueError:\n            self.x = None\n"
                              "        if role == 'guest' or role in ('main', 'gw'):\n            self.y = None\n"
                              "        self.order = sorted(slots, key=lambda s: s.n)\n"
                              "        slots.sort()\n",
        awgbot__agent__gwserver="class GwAgent:\n    def __init__(self, kernel, late):\n"
                                "        self.x = None if late is None else X(kernel, n=3)\n",
        awgbot__agent__x__ops="def f(a):\n    return sorted(a, key=lambda x: x == 'a')\n")
    places = assembly_rules(trees)
    assert sorted((p.line, p.what) for p in places) == [(3, "try"), (7, "строка"), (7, "строка"), (9, "lambda"),
                                                        (9, "sort"), (10, "sort")]
    grown, slack = rule_problems(places, {"awgbot/agent/server.py": {"try": 1, "строка": 1, "sort": 3},
                                          "awgbot/agent/gwserver.py": {"lambda": 2}})
    assert grown == ["awgbot/agent/server.py: «lambda» стало 1 при потолке 0 — строки 9",
                     "awgbot/agent/server.py: «строка» стало 2 при потолке 1 — строки 7, 7"]
    assert slack == ["awgbot/agent/gwserver.py: «lambda» стало меньше — опусти потолок до 0 (записано 2)",
                     "awgbot/agent/server.py: «sort» стало меньше — опусти потолок до 2 (записано 3)"]


def test_the_guard_sees_planted_imports_of_agent_internals_from_legacy_layers():
    trees = planted(
        awgbot__agent__devices__ops="", awgbot__agent__devices__api="", awgbot__agent__devices___rekey="",
        awgbot__agent__slots__link__store="", awgbot__agent__server="", awgbot__agent__enums="",
        awgbot__infra__a="from awgbot.agent.devices import ops, api\nfrom awgbot.agent.devices._rekey import step\n"
                         "from awgbot.agent.devices.model import Device\nfrom awgbot.agent.kernel.db import Kernel\n"
                         "from awgbot.agent import enums\n",
        awgbot__util__b="def f():\n    from awgbot.agent.slots.link.store import Store\n    return Store\n",
        awgbot__runtime__c="from awgbot.agent import server\nimport awgbot.agent.devices\n",
        awgbot__domain__d="from awgbot.agent.devices import ops\n",
        awgbot__bot__e="from awgbot.agent.devices import ops\n")
    assert sorted(arrows(legacy_into_agent(trees))) == [
        "awgbot/infra/a.py → awgbot.agent.devices._rekey",
        "awgbot/infra/a.py → awgbot.agent.devices.ops",
        "awgbot/runtime/c.py → awgbot.agent.devices",
        "awgbot/runtime/c.py → awgbot.agent.server",
        "awgbot/util/b.py → awgbot.agent.slots.link.store"]
