"""Сторожа-потолки: тело модуля агента на чужом объекте — имён и вызовов мимо импорта не прибавляется.

Сторож импортов видит только `import`. Перенесённые тела зависят от соседей иначе, и это три
счёта по `awgbot/agent/**`:

- имя, подставляемое снаружи: присваивание уровня модуля `имя: Any = None`. Модуль такое имя
  не импортирует — его вписывает сборка прежнего пути; по импортам модуль чист, а без вписанного
  падает на первом вызове;
- функция над чужим `self`: функция уровня модуля с первым параметром `self` без аннотации
  класса своего же модуля. Её `self` — объект прежнего слоя: всё, что функция с него берёт, —
  зависимость, которой нет ни в импортах, ни в портах конструктора. Функция, чей `self` назван
  классом своего модуля (`self: "Routing"`), не считается: это метод, записанный вне тела класса;
- вызов соседнего подпакета резерва через `self`: `self.<имя>`, где имя — функция над `self`
  из ДРУГОГО подпакета `awgbot/agent/reserve/*` (в своём подпакете такого имени нет). Подпакеты
  резерва друг друга не импортируют и по импортам независимы, а зовут друг друга через общий
  объект; число пар «подпакет → подпакет» — отдельным потолком.

Цена ошибки: модуль, который «переехал», нельзя ни собрать без прежнего слоя, ни заменить, ни
проверить отдельно — а узнаётся это, когда прежний слой снимают: отказ на первом же вызове у
людей. Потолки только опускаются: убрал места — опусти число здесь же.
"""
from __future__ import annotations

import ast
from typing import Mapping

import pytest

from tests.archkit import (Place, ceiling_problems, group_of, module_level, planted, product_trees,
                           total_problems)

pytestmark = pytest.mark.unit

AGENT = "awgbot/agent/"
RESERVE = "awgbot/agent/reserve/"

# имён `имя: Any = None` уровня модуля, по модулям агента — только вниз
INJECTED = {"awgbot/agent/backups": 18, "awgbot/agent/channels": 33, "awgbot/agent/gw": 41,
            "awgbot/agent/reserve": 386, "awgbot/agent/updates": 7}
# функций уровня модуля над чужим `self`, по модулям агента — только вниз
FOREIGN_SELF = {"awgbot/agent/channels": 34, "awgbot/agent/gw": 71, "awgbot/agent/reserve": 866}
# обращений `self.<функция другого подпакета резерва>`, по подпакету, откуда зовут, — только вниз
SIBLING_CALLS = {"awgbot/agent/reserve/guest": 24, "awgbot/agent/reserve/journal": 292,
                 "awgbot/agent/reserve/move": 411, "awgbot/agent/reserve/opening": 70,
                 "awgbot/agent/reserve/package": 52, "awgbot/agent/reserve/pair": 59,
                 "awgbot/agent/reserve/quorum": 239, "awgbot/agent/reserve/record": 38,
                 "awgbot/agent/reserve/rfpeer": 42, "awgbot/agent/reserve/session": 149,
                 "awgbot/agent/reserve/zone": 7}
SIBLING_PAIRS = 64                                      # пар «подпакет → подпакет» — только вниз

_Func = (ast.FunctionDef, ast.AsyncFunctionDef)


def _is_any(node: ast.expr) -> bool:
    return ((isinstance(node, ast.Name) and node.id == "Any")
            or (isinstance(node, ast.Attribute) and node.attr == "Any")
            or (isinstance(node, ast.Constant) and node.value in ("Any", "typing.Any")))


def injected_names(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Имена уровня модуля агента, объявленные `имя: Any = None`."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(AGENT):
            continue
        for st in module_level(tree.body):
            if (isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and _is_any(st.annotation)
                    and isinstance(st.value, ast.Constant) and st.value.value is None):
                out.append(Place(rel, st.lineno, st.target.id))
    return out


def _self_class(func: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """Первый параметр — `self`: имя класса из его аннотации, без аннотации — пустая строка;
    первый параметр не `self` — None."""
    args = [*func.args.posonlyargs, *func.args.args]
    if not args or args[0].arg != "self":
        return None
    ann = args[0].annotation
    if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
        return ann.value.rpartition(".")[2]
    if isinstance(ann, ast.Name):
        return ann.id
    if isinstance(ann, ast.Attribute):
        return ann.attr
    return ""


def foreign_self_functions(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Функции уровня модуля агента с первым параметром `self`, не названным классом своего модуля."""
    own: dict[str, set[str]] = {}
    for rel, tree in trees.items():
        if rel.startswith(AGENT):
            own.setdefault(group_of(rel), set()).update(n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef))
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(AGENT):
            continue
        for st in tree.body:
            if isinstance(st, _Func):
                cls = _self_class(st)
                if cls is not None and cls not in own[group_of(rel)]:
                    out.append(Place(rel, st.lineno, st.name))
    return out


def sibling_calls(trees: Mapping[str, ast.Module], base: str = RESERVE) -> list[Place]:
    """`self.<имя>` в функциях над `self` подпакета `base/*`, где имя — функция над `self` другого
    подпакета и не своего. «Что» места — `имя → подпакет-хозяин` (при нескольких — первый по порядку)."""
    homes: dict[str, set[str]] = {}
    for rel, tree in trees.items():
        if rel.startswith(base):
            for st in tree.body:
                if isinstance(st, _Func) and _self_class(st) is not None:
                    homes.setdefault(st.name, set()).add(group_of(rel, 4))
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(base):
            continue
        me = group_of(rel, 4)
        for st in tree.body:
            if not (isinstance(st, _Func) and _self_class(st) is not None):
                continue
            for node in ast.walk(st):
                if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"
                        and node.attr in homes and me not in homes[node.attr]):
                    out.append(Place(rel, node.lineno, f"{node.attr} → {sorted(homes[node.attr])[0].rpartition('/')[2]}"))
    return out


def sibling_pairs(places: list[Place]) -> set[str]:
    return {f"{group_of(p.file, 4).rpartition('/')[2]} → {p.what.rpartition(' → ')[2]}" for p in places}


# ── потолки ─────────────────────────────────────────────────────────────────

def test_names_put_into_agent_modules_from_outside_only_go_down():
    grown, slack = ceiling_problems(injected_names(product_trees()), INJECTED)
    assert not grown, ("имя `имя: Any = None` в модуле агента вписывают снаружи — соседа называют портом "
                       "конструктора, а не пустым именем:\n" + grown)
    assert not slack, slack


def test_agent_functions_over_a_foreign_self_only_go_down():
    grown, slack = ceiling_problems(foreign_self_functions(product_trees()), FOREIGN_SELF)
    assert not grown, ("функция уровня модуля над `self` без класса своего модуля исполняется на чужом объекте — "
                       "новое тело берёт соседей аргументами:\n" + grown)
    assert not slack, slack


def test_calls_of_a_sibling_reserve_subpackage_through_self_only_go_down():
    places = sibling_calls(product_trees())
    grown, slack = ceiling_problems(places, SIBLING_CALLS, depth=4)
    assert not grown, ("подпакет резерва зовёт соседний через `self` — связь, которой нет в импортах; "
                       "соседа называют явно:\n" + grown)
    assert not slack, slack


def test_pairs_of_reserve_subpackages_tied_through_self_only_go_down():
    pairs = sibling_pairs(sibling_calls(product_trees()))
    assert len(pairs) <= SIBLING_PAIRS, (f"пар подпакетов резерва, связанных через `self`, стало {len(pairs)} при "
                                         f"потолке {SIBLING_PAIRS}:\n  " + "\n  ".join(sorted(pairs)))
    assert len(pairs) == SIBLING_PAIRS, f"пар стало меньше — опусти потолок до {len(pairs)}"


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_a_planted_injected_name():
    trees = planted(awgbot__agent__x__a="from typing import Any\nimport typing\n"
                                        "fmt: Any = None  # awgbot.util.textfmt\n"
                                        "if True:\n    late: typing.Any = None\n"
                                        "class C:\n    field: Any = None\n"
                                        "def f():\n    local: Any = None\n",
                    awgbot__bot__b="from typing import Any\nx: Any = None\n")
    assert [(p.line, p.what) for p in injected_names(trees)] == [(3, "fmt"), (5, "late")]


def test_a_module_with_real_values_has_no_injected_names():
    trees = planted(awgbot__agent__x__a="from typing import Any, Final\nLIMIT: Final = 3\n"
                                        "cache: dict[str, int] | None = None\nstate: Any = {}\n")
    assert injected_names(trees) == []


def test_the_guard_sees_a_planted_function_over_a_foreign_self():
    trees = planted(awgbot__agent__x__a="class Own:\n    def m(self):\n        return 1\n"
                                        "def bare(self, n):\n    return self.db\n"
                                        "async def typed(self: 'Services'):\n    return self\n"
                                        "def mine(self: 'Own'):\n    return self\n"
                                        "def named(self: Own, /):\n    return self\n"
                                        "def plain(kernel):\n    return kernel\n",
                    awgbot__agent__y__b="def other(self: 'Own'):\n    return self\n")
    found = [(p.file, p.what) for p in foreign_self_functions(trees)]
    assert found == [("awgbot/agent/x/a.py", "bare"), ("awgbot/agent/x/a.py", "typed"),
                     ("awgbot/agent/y/b.py", "other")], "класс соседнего модуля — не свой"


def test_the_guard_sees_a_planted_call_of_a_sibling_subpackage():
    trees = planted(awgbot__agent__reserve__move__a="def _move_go(self):\n    self._jrn_cut()\n    self._move_step()\n"
                                                    "    return self.db\n"
                                                    "def _move_step(self):\n    return helper(self)\n"
                                                    "def helper(x):\n    return x\n",
                    awgbot__agent__reserve__journal__b="def _jrn_cut(self):\n    return self._move_go\n"
                                                       "def helper(self):\n    return 1\n",
                    awgbot__agent__reserve__ops="def run(self):\n    return self._jrn_cut()\n")
    places = sibling_calls(trees)
    assert [(p.file.rpartition("/")[2], p.line, p.what) for p in places] == [
        ("a.py", 2, "_jrn_cut → journal"), ("b.py", 2, "_move_go → move"), ("ops.py", 2, "_jrn_cut → journal")]
    assert sibling_pairs(places) == {"journal → move", "move → journal", "(корень) → journal"}


def test_calls_inside_one_subpackage_are_not_sibling_calls():
    trees = planted(awgbot__agent__reserve__move__a="def _go(self):\n    return self._step()\n",
                    awgbot__agent__reserve__move__b="def _step(self):\n    return self.clock\n",
                    awgbot__agent__slots__c="def _step(self):\n    return self._go()\n")
    assert sibling_calls(trees) == []


def test_the_totals_helper_tells_growth_from_slack():
    one = [Place("awgbot/agent/x/a.py", 3, "fmt")]
    assert total_problems(one, 0)[0] and not total_problems(one, 0)[1]
    assert total_problems(one, 2) == ("", "  стало меньше — опусти потолок до 1 (записано 2)")
    grown, slack = ceiling_problems(one, {"awgbot/agent/y": 1})
    assert "awgbot/agent/x: стало 1 при потолке 0" in grown and "a.py: строки 3" in grown
    assert slack == "  awgbot/agent/y: стало меньше — опусти потолок до 0 (записано 1)"
