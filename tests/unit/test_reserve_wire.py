"""Сборка прежних примесей резерва из функций модулей агента (`reserve/_wire.py`) и
перенесённые части: прежний путь файла отдаёт тот же объект модуля, прежний класс
собран из его функций, имена соседей прежнего слоя поставлены.

Цена ошибки: имя соседа, оставшееся заглушкой, — отказ «у None нет атрибута» в
первом же такте резерва; имя, взятое при импорте там, где прежде бралось при
вызове, — подмена источника в тестах и на стенде перестаёт доходить до тела, а
круговой импорт роняет старт; прежний путь — копия, а не тот же модуль, — подмена
атрибута модуля меняет копию, и сроки стенда остаются боевыми; метод, не попавший
в прежний класс, — «нет атрибута» у сервисов на редком пути.
"""
from __future__ import annotations

import ast
import importlib
import sys
import types
from pathlib import Path

import pytest

from awgbot.domain.services.reserve import _wire

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "awgbot" / "agent" / "reserve"
LEGACY = ROOT / "awgbot" / "domain" / "services" / "reserve"


def _moved() -> list[tuple[str, str]]:
    """(прежний путь модуля, путь модуля агента) перенесённых частей — по файлам сборки прежнего пути."""
    out = []
    for path in sorted(LEGACY.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "sys.modules[__name__] = _m" not in text:
            continue
        tree = ast.parse(text)
        imp = next(n for n in tree.body if isinstance(n, ast.ImportFrom) and n.names[0].asname == "_m")
        old = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        out.append((old, f"{imp.module}.{imp.names[0].name}"))
    return out


MOVED = _moved()


# ── сборка ───────────────────────────────────────────────────────────────────

def _module() -> types.ModuleType:
    m = types.ModuleType("DUMMY_part")

    def plain(self, x):
        return (self.tag, x)

    def static(x):
        return x * 2

    def klass(cls):
        return cls.__name__

    def prop(self):
        return self.tag.upper()

    m.plain, m.static, m.klass, m.prop, m.LIMIT = plain, static, klass, prop, 7
    return m


def test_the_mixin_is_made_of_the_module_functions_and_constants():
    m = _module()
    cls = _wire.mixin("DummyMixin", m, "DUMMY", methods=("plain",), statics=("static",), classmethods=("klass",),
                      props=("prop",), consts=("LIMIT",))

    class Host(cls):
        tag = "a"

    h = Host()
    assert cls.__name__ == "DummyMixin" and cls.__doc__ == "DUMMY" and cls.__module__ == "DUMMY_part"
    assert vars(cls)["plain"] is m.plain, "метод класса — сама функция модуля"
    assert h.plain(1) == ("a", 1) and Host.static(4) == 8 and h.static(4) == 8
    assert Host.klass() == "Host" and h.prop == "A" and Host.LIMIT is m.LIMIT


def test_a_method_patched_on_the_instance_is_seen_by_the_other_functions():
    m = types.ModuleType("DUMMY_part")

    def outer(self):
        return self.inner() + 1

    def inner(self):
        return 1

    m.outer, m.inner = outer, inner
    cls = _wire.mixin("DummyMixin", m, methods=("outer", "inner"))
    obj = type("Host", (cls,), {})()
    obj.inner = lambda: 10
    assert obj.outer() == 11, "вызов своего имени идёт через объект — подмена на экземпляре видна"


def test_a_module_level_name_is_set_now_and_a_function_level_name_at_the_call(monkeypatch):
    src = types.ModuleType("DUMMY_source")
    src.value, src.fn = "first", lambda x: f"first {x}"
    monkeypatch.setitem(sys.modules, "DUMMY_source", src)
    m = types.ModuleType("DUMMY_part")
    _wire.inject(m, {"value": ("DUMMY_source", "value"), "whole": ("DUMMY_source", None)})
    _wire.late(m, {"fn": ("DUMMY_source", "fn"), "lazy": ("DUMMY_source", None)})
    src.value, src.fn = "second", lambda x: f"second {x}"
    assert m.value == "first", "имя уровня модуля — значение на момент импорта, как у прежнего импорта"
    assert m.whole is src
    assert m.fn(1) == "second 1" and m.lazy.value == "second", "имя из функции — значение на момент обращения"


def test_a_late_name_does_not_import_its_source_until_it_is_used():
    m = types.ModuleType("DUMMY_part")
    _wire.late(m, {"gone": ("DUMMY_no_such_module", None)})
    with pytest.raises(ModuleNotFoundError):
        m.gone.anything


# ── перенесённые части ───────────────────────────────────────────────────────

def test_there_are_moved_parts_to_look_at():
    assert MOVED, "ни одной перенесённой части — проверки ниже были бы зелёными даром"


@pytest.mark.parametrize("old,new", MOVED)
def test_the_previous_path_is_the_same_module_object(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


@pytest.mark.parametrize("old,new", MOVED)
def test_no_neighbour_name_is_left_a_stub(old, new):
    module = importlib.import_module(old)
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    stubs = [n.target.id for n in tree.body
             if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and isinstance(n.annotation, ast.Name)
             and n.annotation.id == "Any" and isinstance(n.value, ast.Constant) and n.value.value is None]
    left = [name for name in stubs if getattr(module, name) is None]
    assert left == [], f"{new}: имена соседей остались заглушками"


def _unwrapped(value):
    """Функция под обёрткой класса: свойство, статический метод и метод класса — их тело."""
    if isinstance(value, property):
        return value.fget
    if isinstance(value, (staticmethod, classmethod)):
        return value.__func__
    return value


def _built(module) -> list[type]:
    """Прежние классы-примеси, собранные из функций модуля (сборка кладёт их в сам модуль)."""
    return [v for v in vars(module).values() if isinstance(v, type) and v.__module__ == module.__name__
            and any(_unwrapped(x) is getattr(module, k, None) for k, x in vars(v).items() if callable(_unwrapped(x)))]


@pytest.mark.parametrize("old,new", MOVED)
def test_every_function_of_the_part_taking_self_is_on_the_previous_class(old, new, monkeypatch):
    # сверка — по самому прежнему классу, а не по собранным сервисам: одно имя у двух примесей закрывает
    # порядок наследования. Общие фикстуры подменяют отдельные методы прежних классов на время теста —
    # здесь смотрим сборку как есть, их подмены снимаются
    from awgbot.domain.services import Services
    monkeypatch.undo()
    module = importlib.import_module(new)
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    own = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
           and n.args.args and n.args.args[0].arg == "self"]
    classes = _built(module)
    assert classes or not own, f"{new}: прежний класс не собран"
    missing = [name for name in own
               if not any(_unwrapped(vars(c).get(name)) is getattr(module, name) for c in classes)]
    assert missing == [], f"{new}: функции с первым аргументом self не стали методами прежнего класса"
    stray = [c.__name__ for c in classes if not issubclass(Services, c)]
    assert stray == [], f"{new}: прежний класс не входит в сервисы"


@pytest.mark.parametrize("old,new", MOVED)
def test_the_agent_part_imports_nothing_of_the_previous_layer(old, new):
    module = importlib.import_module(new)
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        mods = [node.module or ""] if isinstance(node, ast.ImportFrom) else \
            [a.name for a in node.names] if isinstance(node, ast.Import) else []
        bad += [m for m in mods if m.startswith(("awgbot.domain", "awgbot.infra", "awgbot.util", "awgbot.runtime",
                                                 "awgbot.bot"))]
        if isinstance(node, ast.ImportFrom) and node.level:
            bad.append(f"относительный импорт уровня {node.level}")
    assert bad == [], f"{new}: {bad}"
