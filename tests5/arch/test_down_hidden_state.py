"""Сторожа-потолки: память на чужом объекте и подмена модуля — скрытых связей не прибавляется.

Два счёта по всему `awgbot/**`:

- память на чужом объекте: ключ строкой в `….__dict__["_имя"]`, `.__dict__.get("_имя")`,
  `.setdefault(…)`, `.pop(…)`. Так тело хранит своё состояние на объекте, который ему не
  принадлежит, — у поля нет ни объявления, ни владельца. Счёт — по частям; а ключи, названные
  больше чем в одном файле, — закрытым перечнем «ключ файл»
  (`down_dict_keys.txt` рядом): два файла, знающие одно имя в чужом `__dict__`, —
  договор о данных, которого нет ни в одном договоре;
- подмена модуля: `sys.modules[...] = …` (и `setdefault`/`update` на нём). Путь импорта
  отдаёт вместо себя другой модуль — зависимость «кто на самом деле исполняет» не видна
  ни импортам, ни поиску по имени. Счёт — по частям.

Цена ошибки: поле переименовали в одном файле — второй молча читает пустое и решает по
умолчанию (переезд идёт без отметки, повтор считается первым разом); подменённый модуль сняли —
падает импорт у того, кто о подмене не знал. Потолки и перечень только убывают.
"""
from __future__ import annotations

import ast
from typing import Mapping


from tests5.kit.arch import ROOT, Place, ceiling_problems, closed_list_problems, planted, product_trees


SHARED_LIST = ROOT / "tests5" / "arch" / "down_dict_keys.txt"

# ключей строкой в чужом `__dict__`, по частям — только вниз
DICT_KEYS = {"awgbot/agent": 157}
SHARED_CEILING = 22                                     # строк «ключ файл» у ключей из нескольких файлов — только вниз
# подмен `sys.modules[...] = …`, по частям — только вниз
MODULE_SWAPS: dict[str, int] = {}

_DICT_CALLS = frozenset({"get", "setdefault", "pop"})
_SWAP_CALLS = frozenset({"setdefault", "update", "__setitem__"})


def _is_dict(node: ast.expr) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "__dict__"


def _text(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def dict_keys(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Ключи строкой в `….__dict__[…]` и в `.__dict__.get/setdefault/pop(…)`; «что» места — ключ."""
    out = []
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            key = None
            if isinstance(node, ast.Subscript) and _is_dict(node.value):
                key = _text(node.slice)
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in _DICT_CALLS and _is_dict(node.func.value) and node.args):
                key = _text(node.args[0])
            if key is not None:
                out.append(Place(rel, node.lineno, key))
    return out


def shared_keys(places: list[Place]) -> set[str]:
    """Строки «ключ файл» для ключей, названных больше чем в одном файле."""
    files: dict[str, set[str]] = {}
    for p in places:
        files.setdefault(p.what, set()).add(p.file)
    return {f"{key} {f}" for key, fs in files.items() if len(fs) > 1 for f in fs}


def _is_sys_modules(node: ast.expr, names: set[str]) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "modules":
        return isinstance(node.value, ast.Name) and node.value.id in names
    return isinstance(node, ast.Name) and node.id == "modules" and "modules" in names


def module_swaps(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Записи в `sys.modules`: присваивание по ключу и `setdefault`/`update`/`__setitem__`."""
    out = []
    for rel, tree in trees.items():
        names = {"sys"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.asname for a in node.names if a.name == "sys" and a.asname}
            elif isinstance(node, ast.ImportFrom) and node.module == "sys" and not node.level:
                names |= {a.asname or a.name for a in node.names if a.name == "modules"}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if isinstance(t, ast.Subscript) and _is_sys_modules(t.value, names):
                        out.append(Place(rel, node.lineno, f"sys.modules[{ast.unparse(t.slice)}] ="))
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in _SWAP_CALLS and _is_sys_modules(node.func.value, names)):
                out.append(Place(rel, node.lineno, f"sys.modules.{node.func.attr}"))
    return out


# ── потолки ─────────────────────────────────────────────────────────────────

def test_keys_kept_in_a_foreign_dict_only_go_down():
    grown, slack = ceiling_problems(dict_keys(product_trees()), DICT_KEYS, depth=2)
    assert not grown, ("ключ строкой в чужом `__dict__` — память без объявления и владельца; "
                       "состояние держит свой объект модуля:\n" + grown)
    assert not slack, slack


def test_dict_keys_known_to_several_files_are_a_closed_list():
    grown, gone = closed_list_problems(shared_keys(dict_keys(product_trees())), SHARED_LIST, SHARED_CEILING)
    assert not grown, ("одно имя в чужом `__dict__` знают несколько файлов — договор о данных мимо договоров "
                       "(«ключ файл»):\n" + grown)
    assert not gone, gone


def test_module_swaps_only_go_down():
    grown, slack = ceiling_problems(module_swaps(product_trees()), MODULE_SWAPS, depth=2)
    assert not grown, ("запись в `sys.modules` подменяет модуль — кто исполняет, не видно ни импортам, ни поиску; "
                       "переезд заканчивают правкой импортов:\n" + grown)
    assert not slack, slack


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_planted_dict_keys_of_every_form():
    trees = planted(awgbot__agent__x__a="def f(self, other):\n    self.__dict__['_seen'] = 1\n"
                                        "    a = other.__dict__.get('_seen')\n"
                                        "    b = self.__dict__.setdefault('_cache', {})\n"
                                        "    return vars(self).pop('_gone', None), self.p.__dict__.pop('_gone', None)\n",
                    awgbot__core__b="def g(ns):\n    return ns.__dict__['_seen']\n")
    places = dict_keys(trees)
    assert sorted((p.file, p.line, p.what) for p in places) == [
        ("awgbot/agent/x/a.py", 2, "_seen"), ("awgbot/agent/x/a.py", 3, "_seen"),
        ("awgbot/agent/x/a.py", 4, "_cache"), ("awgbot/agent/x/a.py", 5, "_gone"),
        ("awgbot/core/b.py", 2, "_seen")]
    assert shared_keys(places) == {"_seen awgbot/agent/x/a.py", "_seen awgbot/core/b.py"}


def test_a_dict_of_ones_own_data_is_not_a_foreign_memory():
    trees = planted(awgbot__agent__x__a="def f(self, key, row):\n    data = {'_seen': 1}\n"
                                        "    return data['_seen'], row.get('_seen'), self.__dict__[key], self.__dict__\n")
    assert dict_keys(trees) == [], "ключ переменной сторож не видит — считаются только названные строкой"


def test_the_guard_sees_planted_module_swaps_of_every_form():
    trees = planted(awgbot__common__a="import sys\nimport sys as _s\nfrom sys import modules\n"
                                      "from awgbot.agent.x import a as _m\n"
                                      "sys.modules[__name__] = _m\n"
                                      "_s.modules['awgbot.common.old'] = _m\n"
                                      "modules['awgbot.common.older'] = _m\n"
                                      "sys.modules.setdefault('x', _m)\n")
    assert sorted((p.line, p.what) for p in module_swaps(trees)) == [
        (5, "sys.modules[__name__] ="), (6, "sys.modules['awgbot.common.old'] ="),
        (7, "sys.modules['awgbot.common.older'] ="), (8, "sys.modules.setdefault")]


def test_reading_the_loaded_modules_is_not_a_swap():
    trees = planted(awgbot__common__a="import sys\nmodules = {}\nm = sys.modules.get('x')\n"
                                      "n = sys.modules['y']\nmodules['z'] = m\ndel sys.modules['q']\n")
    assert module_swaps(trees) == []


def test_the_walk_sees_the_whole_product():
    """Сторож не зелёный по пустоте: файлов продукта — сотни, ключи в чужом `__dict__` находятся."""
    trees = product_trees()
    assert len(trees) >= 1000, f"файлов в обходе {len(trees)} — сторож смотрит не туда"
    assert len(dict_keys(trees)) >= 100
