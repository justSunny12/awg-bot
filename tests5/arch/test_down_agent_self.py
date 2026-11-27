"""Сторожа-потолки: тело модуля агента на чужом объекте — имён и вызовов мимо импорта не прибавляется.

Сторож импортов видит только `import`. Тело модуля может зависеть от соседей иначе, и это два
счёта по `awgbot/agent/**`:

- имя, подставляемое снаружи: присваивание уровня модуля `имя: Any = None`. Модуль такое имя
  не импортирует — его вписывает снаружи тот, кто загрузился раньше; по импортам модуль чист, а без
  вписанного падает на первом вызове;
- функция над чужим `self`: функция уровня модуля с первым параметром `self` без аннотации
  класса своего же модуля. Её `self` — чужой объект: всё, что функция с него берёт, —
  зависимость, которой нет ни в импортах, ни в портах конструктора. Функция, чей `self` назван
  классом своего модуля (`self: "Routing"`), не считается: это метод, записанный вне тела класса.

Цена ошибки: модуль нельзя ни собрать без того, кто вписывает ему имена и даёт `self`, ни
заменить, ни проверить отдельно — а узнаётся это отказом на первом же вызове у людей. Потолки только опускаются: убрал места — опусти число здесь же.
"""
from __future__ import annotations

import ast
from typing import Mapping


from tests5.kit.arch import (Place, ceiling_problems, group_of, module_level, planted, product_trees,
                           total_problems)


AGENT = "awgbot/agent/"

# имён `имя: Any = None` уровня модуля, по модулям агента — только вниз
INJECTED: dict[str, int] = {}
# функций уровня модуля над чужим `self`, по модулям агента — только вниз
FOREIGN_SELF: dict[str, int] = {}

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


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_a_planted_injected_name():
    trees = planted(awgbot__agent__x__a="from typing import Any\nimport typing\n"
                                        "fmt: Any = None  # awgbot.render.textfmt\n"
                                        "if True:\n    late: typing.Any = None\n"
                                        "class C:\n    field: Any = None\n"
                                        "def f():\n    local: Any = None\n",
                    awgbot__core__b="from typing import Any\nx: Any = None\n")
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


def test_the_totals_helper_tells_growth_from_slack():
    one = [Place("awgbot/agent/x/a.py", 3, "fmt")]
    assert total_problems(one, 0)[0] and not total_problems(one, 0)[1]
    assert total_problems(one, 2) == ("", "  стало меньше — опусти потолок до 1 (записано 2)")
    grown, slack = ceiling_problems(one, {"awgbot/agent/y": 1})
    assert "awgbot/agent/x: стало 1 при потолке 0" in grown and "a.py: строки 3" in grown
    assert slack == "  awgbot/agent/y: стало меньше — опусти потолок до 0 (записано 1)"


def test_the_walk_sees_the_files_of_the_agent():
    """Сторож не зелёный по пустоте: файлов агента — сотни."""
    trees = product_trees()
    assert sum(rel.startswith(AGENT) for rel in trees) >= 500
