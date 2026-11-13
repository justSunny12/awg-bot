"""Сторожа-потолки: класс агента не становится предком и заготовкой класса вне агента.

Наследник получает внутренности предка мимо договора: общий `self`, закрытые поля, порядок
разрешения методов. Пока класс слушателя, базы или сервисов прежнего слоя собран из частей,
объявленных в `awgbot/agent/**`, правка модуля агента — правка и того класса.

- Наследование. `class X(Предок)` в любом файле `awgbot/**` вне `awgbot/agent/`, где предок
  объявлен в агенте. Чей предок, решает не имя, а разбор до оператора `class`: импорт на любом
  уровне, псевдоним (`as`, `Base = Имя`), цепочка от модуля (`m.Имя`), перевоз через третий
  файл и файл прежнего пути, подменяющий себя модулем агента (`sys.modules[__name__] = …`).
  Сюда же — `type("X", (Предок,), {…})` с предком из агента. Исключения и типы данных агента —
  тоже предки: отказ, унаследованный вне части, меняется вместе с модулем. Закрытый перечень
  «файл Класс(Предок) ← файл агента» — `tests/fixtures/arch_down_part_inherit.txt`.
- Сборка класса из функций модуля. Функция вне агента, которая сама делает класс
  (`type(имя, предки, словарь)` не литералом), — сборщик; вызов сборщика, которому передан
  модуль агента, даёт прежнему слою класс из тел агента — то же наследование без слова
  `class`. Счёт сборщиков и собранных классов — по пакетам.

Цена ошибки: поле или метод части переименовали «внутри модуля» — слушатель канала или объект
базы на хосте падает при первом обращении, а не при импорте; сторож договоров этого не видит,
потому что импорта мимо договора в файле-наследнике может и не быть. Всё только убывает.
"""
from __future__ import annotations

import ast
from typing import Mapping

import pytest

from tests.archkit import ROOT, Place, ceiling_problems, class_home, closed_list_problems, planted, product_trees

pytestmark = pytest.mark.unit

AGENT = "awgbot/agent/"
INHERIT_LIST = ROOT / "tests" / "fixtures" / "arch_down_part_inherit.txt"

INHERIT_CEILING = 22                                    # строк «файл Класс(Предок) ← файл агента» — только вниз
BUILDERS = {"awgbot/domain/services": 1}                # функций, собирающих класс через type(…), — только вниз
BUILT = {"awgbot/domain/gateway": 9, "awgbot/domain/services": 75}   # классов, собранных из модуля агента


def _type_call(node: ast.AST) -> ast.Call | None:
    """`type(имя, предки, словарь)` — вызов, делающий класс."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "type"
            and len(node.args) + len(node.keywords) == 3):
        return node
    return None


def inherited(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Наследования вне агента от класса, объявленного в агенте; «что» — `Класс(Предок) ← файл`."""
    home = class_home(trees)
    out = []
    for rel, tree in trees.items():
        if rel.startswith(AGENT):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                name, bases = node.name, list(node.bases)
            elif (call := _type_call(node)) is not None and call.args and len(call.args) > 1 \
                    and isinstance(call.args[1], (ast.Tuple, ast.List)):
                name, bases = "type", list(call.args[1].elts)
            else:
                continue
            for base in bases:
                at = home.of(rel, base)
                if at is not None and at.file.startswith(AGENT):
                    out.append(Place(rel, node.lineno, f"{name}({at.what}) ← {at.file}"))
    return out


def lines(places: list[Place]) -> set[str]:
    return {f"{p.file} {p.what}" for p in places}


def _legacy(rel: str) -> bool:
    return not rel.startswith((AGENT, "awgbot/proto/"))


def class_builders(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Функции вне агента и провода, собирающие класс вызовом `type(имя, предки, словарь)`."""
    out = []
    for rel, tree in trees.items():
        if not _legacy(rel):
            continue
        for func in ast.walk(tree):
            if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) \
                    and any(_type_call(n) is not None for n in ast.walk(func)):
                out.append(Place(rel, func.lineno, getattr(func, "name", "lambda")))
    return out


def built_from_agent(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Вызовы сборщиков класса, которым передан модуль агента (имя, связанное импортом с
    файлом `awgbot/agent/**`, — позиционно или по имени параметра)."""
    names = {p.what for p in class_builders(trees)} - {"lambda"}
    home = class_home(trees)
    out = []
    for rel, tree in trees.items():
        if not _legacy(rel) or not names:
            continue
        bound = home.names(rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if (f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else "") not in names:
                continue
            for arg in (*node.args, *(k.value for k in node.keywords)):
                b = bound.get(arg.id) if isinstance(arg, ast.Name) else None
                if b is None or b[0] not in ("module", "from"):
                    continue
                target = home.file_of(b[1] if b[0] == "module" else f"{b[1]}.{b[2]}")
                if target is not None and target.startswith(AGENT):
                    out.append(Place(rel, node.lineno, target))
                    break
    return out


# ── потолки ─────────────────────────────────────────────────────────────────

def test_classes_outside_the_agent_inheriting_an_agent_class_are_a_closed_list():
    grown, gone = closed_list_problems(lines(inherited(product_trees())), INHERIT_LIST, INHERIT_CEILING)
    assert not grown, ("класс вне агента наследует класс, объявленный в агенте, — часть отдаёт наружу договор, "
                       "а не предка: собери композицией («файл Класс(Предок) ← файл агента»):\n" + grown)
    assert not gone, gone


def test_functions_building_a_class_outside_the_agent_only_go_down():
    grown, slack = ceiling_problems(class_builders(product_trees()), BUILDERS)
    assert not grown, "вне агента прибавилась функция, собирающая класс через type(…):\n" + grown
    assert not slack, slack


def test_classes_built_from_the_bodies_of_an_agent_module_only_go_down():
    grown, slack = ceiling_problems(built_from_agent(product_trees()), BUILT)
    assert not grown, ("прежний слой собрал ещё один класс из функций модуля агента — это наследование "
                       "без слова class:\n" + grown)
    assert not slack, slack


# ── сторож видит подложенное ────────────────────────────────────────────────

_AGENT = dict(
    awgbot__agent__x__parts="class SessionMixin:\n    pass\n\n\nclass Gone(Exception):\n    pass\n",
    awgbot__agent__x__ops="def step(self):\n    return 1\n",
    awgbot__agent__x____init__="")


def test_the_guard_sees_an_agent_ancestor_behind_every_disguise():
    """Имя предка в файле-наследнике может быть каким угодно: считается то, где стоит `class`."""
    trees = planted(
        **_AGENT,
        # прежний путь: файл подменяет себя модулем агента
        awgbot__runtime__link__session="import sys\nfrom awgbot.agent.x import parts as _same\n"
                                       "sys.modules[__name__] = _same\n",
        awgbot__runtime__link____init__="from .session import SessionMixin\n\n\n"
                                        "class Server(SessionMixin):\n    pass\n",
        # псевдоним при импорте и присваиванием, импорт внутри функции
        awgbot__infra__a="from awgbot.agent.x.parts import SessionMixin as _S\nBase = _S\n\n\n"
                         "class A(Base):\n    pass\n\n\n"
                         "def make():\n    from awgbot.agent.x.parts import Gone\n\n"
                         "    class Local(Gone):\n        pass\n    return Local\n",
        # цепочка от модуля и перевоз через третий файл
        awgbot__util__carry="from awgbot.agent.x.parts import SessionMixin\n",
        awgbot__domain__b="import awgbot.agent.x.parts as p\nfrom awgbot.util import carry\n\n\n"
                          "class B(p.SessionMixin):\n    pass\n\n\n"
                          "class C(carry.SessionMixin):\n    pass\n",
        # класс без слова class
        awgbot__bot__c="from awgbot.agent.x.parts import SessionMixin\n"
                       "D = type('D', (SessionMixin,), {})\n")
    assert sorted(lines(inherited(trees))) == [
        "awgbot/bot/c.py type(SessionMixin) ← awgbot/agent/x/parts.py",
        "awgbot/domain/b.py B(SessionMixin) ← awgbot/agent/x/parts.py",
        "awgbot/domain/b.py C(SessionMixin) ← awgbot/agent/x/parts.py",
        "awgbot/infra/a.py A(SessionMixin) ← awgbot/agent/x/parts.py",
        "awgbot/infra/a.py Local(Gone) ← awgbot/agent/x/parts.py",
        "awgbot/runtime/link/__init__.py Server(SessionMixin) ← awgbot/agent/x/parts.py"]


def test_own_ancestors_and_inheritance_inside_the_agent_are_not_counted():
    """Одноимённый класс своего слоя — не предок из агента; внутри агента правило другое."""
    trees = planted(
        **_AGENT,
        awgbot__agent__y__ops="from awgbot.agent.x.parts import SessionMixin\n\n\n"
                              "class Inside(SessionMixin):\n    pass\n",
        awgbot__runtime__pair__inbound="class SessionMixin:\n    pass\n",
        awgbot__runtime__pair__client="from .inbound import SessionMixin\n\n\n"
                                      "class Client(SessionMixin, dict):\n    pass\n")
    assert inherited(trees) == []


def test_the_guard_sees_a_class_built_from_the_functions_of_an_agent_module():
    trees = planted(
        **_AGENT,
        awgbot__domain__wire="def mixin(name, module, methods=(), bases=()):\n"
                             "    return type(name, bases, {n: getattr(module, n) for n in methods})\n",
        awgbot__domain__keys="from awgbot.agent.x import ops as _m\nfrom awgbot.domain import wire\n"
                             "_m.KeysMixin = wire.mixin('KeysMixin', _m, methods=('step',))\n",
        awgbot__domain__named="from awgbot.agent.x import ops\nfrom awgbot.domain.wire import mixin\n"
                              "X = mixin('X', module=ops)\n",
        awgbot__domain__own="from awgbot.domain import other\nfrom awgbot.domain.wire import mixin\n"
                            "Y = mixin('Y', other)\n",
        awgbot__domain__other="",
        awgbot__proto__client="def remote(api):\n    return type('Remote', (), {})\n")
    assert [(p.file, p.what) for p in class_builders(trees)] == [("awgbot/domain/wire.py", "mixin")]
    assert sorted((p.file, p.line, p.what) for p in built_from_agent(trees)) == [
        ("awgbot/domain/keys.py", 3, "awgbot/agent/x/ops.py"),
        ("awgbot/domain/named.py", 3, "awgbot/agent/x/ops.py")]
    grown, slack = ceiling_problems(built_from_agent(trees), {"awgbot/domain/(корень)": 3})
    assert not grown and "опусти потолок до 2" in slack
