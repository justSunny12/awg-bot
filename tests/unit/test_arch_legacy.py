"""Сторож фасада перехода (`awgbot/agent/legacy.py`).

Фасад держит прежние имена методов, пока места вызова не перешли на договоры
модулей. Он обязан оставаться таблицей: запись указывает на существующий
публичный метод `Api` модуля, своей логики и наследования у фасада нет —
иначе переходный слой становится постоянным, и в нём заводится код, который
не принадлежит ни одному модулю.
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Mapping

import pytest

from awgbot.agent import legacy
from awgbot.agent.legacy import Legacy
from tests.archkit import PKG, inherit_problems

pytestmark = pytest.mark.unit

FACADE = PKG / "agent" / "legacy.py"


def api_methods(path: Path) -> set[str] | None:
    """Публичные методы класса `Api` файла договора; `None` — класса нет."""
    if not path.is_file():
        return None
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ClassDef) and node.name == "Api":
            return {fn.name for fn in node.body if isinstance(fn, ast.FunctionDef) and not fn.name.startswith("_")}
    return None


def table_problems(names: Mapping[str, tuple[str, str]], agent: Path = PKG / "agent") -> list[str]:
    """«имя: что не так» по каждой записи таблицы имён."""
    out: list[str] = []
    for old, target in sorted(names.items()):
        if not (isinstance(old, str) and old.isidentifier() and not old.startswith("_")):
            out.append(f"{old}: прежнее имя — публичное имя метода")
            continue
        if not (isinstance(target, tuple) and len(target) == 2 and all(isinstance(t, str) for t in target)):
            out.append(f"{old}: запись — (модуль, метод)")
            continue
        module, method = target
        if module == "kernel" or not all(bit.isidentifier() and not bit.startswith("_") for bit in module.split(".")):
            out.append(f"{old}: {module} — не модуль агента")
            continue
        methods = api_methods(agent.joinpath(*module.split("."), "api.py"))
        if methods is None:
            out.append(f"{old}: у модуля {module} нет договора api.py с классом Api")
        elif method not in methods:
            out.append(f"{old}: в Api модуля {module} нет публичного метода {method}")
    return out


def facade_problems(src: str) -> list[str]:
    """Чем файл фасада больше, чем таблица и передача вызова."""
    tree = ast.parse(src)
    out: list[str] = []
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    if [c.name for c in classes] != ["Legacy"]:
        out.append(f"классы: {[c.name for c in classes]} — нужен один Legacy")
    for cls in classes:
        if cls.bases or cls.keywords:
            out.append(f"class {cls.name}: наследование")
        extra = sorted({n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
                       - {"__init__", "__getattr__"})
        if extra:
            out.append(f"class {cls.name}: свои методы {extra}")
    functions = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if functions:
        out.append(f"функции модуля: {functions}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods = [("." * node.level) + (node.module or "")]
        else:
            continue
        for mod in mods:
            if mod.startswith(".") or mod.split(".")[0] == "awgbot":
                out.append(f"импорт {mod}: исполнителей фасад получает конструктором")
    return out


# ── сторож ───────────────────────────────────────────────────────────────────

def test_every_line_of_the_table_points_at_a_public_method_of_a_module_api():
    assert table_problems(legacy.NAMES) == []


def test_the_table_is_empty_until_the_first_module_moves():
    """Модулей с договором ещё нет — и записей нет. Первая запись приходит
    вместе с первым переехавшим методом; тогда эта проверка снимается."""
    assert dict(legacy.NAMES) == {}


def test_the_facade_is_a_table_and_a_pass_through_and_nothing_else():
    src = FACADE.read_text(encoding="utf-8")
    assert facade_problems(src) == []
    assert inherit_problems(FACADE) == []


# ── поведение ────────────────────────────────────────────────────────────────

class _Devices:
    def add(self, profile: int, name: str) -> str:
        return f"{profile}:{name}"


def test_an_old_name_reaches_the_method_of_the_module(monkeypatch):
    monkeypatch.setattr(legacy, "NAMES", {"devices_add": ("devices", "add")})
    facade = Legacy({"devices": _Devices()})
    assert facade.devices_add(12, "телефон") == "12:телефон"
    assert facade.devices_add == facade.devices_add          # тот же связанный метод исполнителя


@pytest.mark.parametrize("name", ["devices_remove", "add", "_apis_", "__deepcopy__"])
def test_a_name_out_of_the_table_is_no_attribute(monkeypatch, name):
    monkeypatch.setattr(legacy, "NAMES", {"devices_add": ("devices", "add")})
    facade = Legacy({"devices": _Devices()})
    with pytest.raises(AttributeError):
        getattr(facade, name)


def test_a_name_of_a_module_that_is_not_in_this_role_is_no_attribute(monkeypatch):
    monkeypatch.setattr(legacy, "NAMES", {"devices_add": ("devices", "add")})
    with pytest.raises(AttributeError, match="devices_add"):
        Legacy({}).devices_add


# ── сторож видит нарушения ───────────────────────────────────────────────────

@pytest.fixture
def agent_tree(tmp_path):
    api = tmp_path / "devices" / "api.py"
    api.parent.mkdir()
    api.write_text("class Api:\n    def add(self, profile: int, name: str) -> int: ...\n"
                   "    def _inner(self) -> None: ...\n\nclass Other:\n    def hidden(self) -> None: ...\n",
                   encoding="utf-8")
    (tmp_path / "users").mkdir()
    (tmp_path / "users" / "api.py").write_text("def add() -> None: ...\n", encoding="utf-8")
    return tmp_path


def test_the_table_guard_passes_a_true_line(agent_tree):
    assert table_problems({"devices_add": ("devices", "add")}, agent_tree) == []


@pytest.mark.parametrize("names, what", [
    ({"devices_add": ("device", "add")}, "нет договора"),            # модуля нет
    ({"users_add": ("users", "add")}, "нет договора"),               # файл есть, класса Api нет
    ({"devices_drop": ("devices", "drop")}, "нет публичного метода"),
    ({"devices_inner": ("devices", "_inner")}, "нет публичного метода"),
    ({"devices_hidden": ("devices", "hidden")}, "нет публичного метода"),   # метод чужого класса
    ({"db_tx": ("kernel", "tx")}, "не модуль агента"),
    ({"x": ("devices/../devices", "add")}, "не модуль агента"),
    ({"_private": ("devices", "add")}, "публичное имя"),
    ({"devices_add": "devices.add"}, "(модуль, метод)"),
])
def test_the_table_guard_catches_a_false_line(agent_tree, names, what):
    found = table_problems(names, agent_tree)
    assert len(found) == 1 and what in found[0]


@pytest.mark.parametrize("src, what", [
    ("class Legacy(Base):\n    pass\n", "наследование"),
    ("class Legacy(metaclass=M):\n    pass\n", "наследование"),
    ("class Legacy:\n    def devices_add(self, a):\n        return a + 1\n", "свои методы"),
    ("class Legacy:\n    async def poll(self):\n        return 1\n", "свои методы"),
    ("class Legacy:\n    pass\n\nclass Helper:\n    pass\n", "классы"),
    ("class Legacy:\n    pass\n\ndef helper():\n    return 1\n", "функции модуля"),
    ("from awgbot.agent.devices import api\n\nclass Legacy:\n    pass\n", "импорт"),
    ("from .kernel import db\n\nclass Legacy:\n    pass\n", "импорт"),
])
def test_the_facade_guard_catches_logic_inheritance_and_imports(src, what):
    assert any(what in line for line in facade_problems(src)), facade_problems(src)
