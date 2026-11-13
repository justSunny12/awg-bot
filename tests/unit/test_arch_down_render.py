"""Сторож: общие слова и форматтеры `awgbot/render/**` ничего не получают мимо аргументов.

`render` — пакет, которым пользуются и агент, и бот: слова, время, объёмы. Настроек установки он
не читает, и по импортам это видно. Мимо импортов настройка попадает в него тремя путями, и это
три счёта:

- имя, подставляемое снаружи: присваивание уровня модуля `имя: Any = None`. Модуль его не
  импортирует — вписывает тот, кто загрузился раньше; без вписанного форматтер падает на первом
  вызове, а с вписанным читает настройку, которой в его аргументах нет;
- импорт настроек установки (`awgbot.common.config`, `awgbot.common.settings`) — где угодно в
  файле, в том числе внутри функции;
- запись в модуль `render` снаружи: `<модуль render>.<имя> = …` и `setattr(<модуль render>, …)` в
  файле вне `render`. Модуль назван в файле импортом (в том числе прежним путём
  `awgbot.util.timeutil` — это тот же объект).

Цена ошибки: правило, зависящее от настройки (порог «на связи»), считается в форматтере, а не у
владельца, и второй его экземпляр у агента расходится с первым молча; пакет нельзя ни собрать, ни
проверить без того, кто в него пишет. Потолки только опускаются.
"""
from __future__ import annotations

import ast
from typing import Mapping

import pytest

from tests.archkit import Place, module_level, planted, product_trees, total_problems

pytestmark = pytest.mark.unit

RENDER = "awgbot/render/"
_RENDER_MOD = "awgbot.render"
_SAME = ("awgbot.util.timeutil",)                       # прежний путь: тот же объект пакета render/timeutil
_SETTINGS = ("awgbot.common.config", "awgbot.common.settings")
_RULE = ("handshake_is_online", "app.online_handshake_seconds")

INJECTED = 0                                            # имён `имя: Any = None` в render
SETTINGS_IMPORTS = 0                                    # импортов настроек установки в render
# Записей в модули render снаружи — только вниз. Одна: пояс показа пакета времени ставит прежний
# путь (`awgbot/util/timeutil/__init__.py`, `TZ`) — форматтеры экранов берут пояс из пакета, а не
# аргументом; уйдёт, когда вызывающие перейдут на явный пояс (`render/moment`).
OUTSIDE_WRITES = 1


def _is_any(node: ast.expr) -> bool:
    return ((isinstance(node, ast.Name) and node.id == "Any")
            or (isinstance(node, ast.Attribute) and node.attr == "Any")
            or (isinstance(node, ast.Constant) and node.value in ("Any", "typing.Any")))


def injected_names(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Имена уровня модуля `render`, объявленные `имя: Any = None`."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(RENDER):
            continue
        for st in module_level(tree.body):
            if (isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and _is_any(st.annotation)
                    and isinstance(st.value, ast.Constant) and st.value.value is None):
                out.append(Place(rel, st.lineno, st.target.id))
    return out


def _imported(tree: ast.AST) -> list[tuple[int, str, str]]:
    """(строка, полное имя, имя в файле) каждого абсолютного импорта, на любой глубине."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                # `import a.b.c` связывает `a`; с `as` — весь путь под новым именем
                out.append((node.lineno, a.name, a.asname or a.name.partition(".")[0]))
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            for a in node.names:
                out.append((node.lineno, f"{node.module}.{a.name}", a.asname or a.name))
    return sorted(out)


def _under(name: str, base: str) -> bool:
    return name == base or name.startswith(base + ".")


def settings_imports(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Импорты настроек установки в файлах `render` — модулем или именем из него."""
    return [Place(rel, line, full)
            for rel, tree in trees.items() if rel.startswith(RENDER)
            for line, full, _name in _imported(tree) if any(_under(full, s) for s in _SETTINGS)]


def _render_names(tree: ast.AST) -> set[str]:
    """Имена файла, связанные импортом с модулем `render` (или прежним путём того же объекта)."""
    return {name for _line, full, name in _imported(tree)
            if (_under(full, _RENDER_MOD) and full != _RENDER_MOD) or any(_under(full, s) for s in _SAME)}


def outside_writes(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Присваивания атрибуту модуля `render` и `setattr` над ним в файлах вне `render`."""
    out = []
    for rel, tree in trees.items():
        if rel.startswith(RENDER):
            continue
        names = _render_names(tree)
        if not names:
            continue
        for node in ast.walk(tree):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = [t for group in node.targets
                           for t in (group.elts if isinstance(group, (ast.Tuple, ast.List)) else [group])]
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets = [node.target]
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr"
                  and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in names):
                what = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else "?"
                out.append(Place(rel, node.lineno, f"{node.args[0].id}.{what}"))
            for t in targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id in names:
                    out.append(Place(rel, node.lineno, f"{t.value.id}.{t.attr}"))
    return sorted(out)


def online_rule(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Следы правила «на связи» в `render`: прежняя функция правила или имя настройки порога."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(RENDER):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _RULE:
                out.append(Place(rel, node.lineno, node.name))
            elif isinstance(node, ast.Constant) and node.value in _RULE:
                out.append(Place(rel, node.lineno, str(node.value)))
    return out


# ── потолки ─────────────────────────────────────────────────────────────────

def test_render_has_no_names_put_in_from_outside():
    grown, slack = total_problems(injected_names(product_trees()), INJECTED)
    assert not grown, ("имя `имя: Any = None` в render вписывают снаружи — значение форматтеру даёт вызывающий, "
                       "аргументом:\n" + grown)
    assert not slack, slack


def test_render_does_not_import_the_installation_settings():
    grown, slack = total_problems(settings_imports(product_trees()), SETTINGS_IMPORTS)
    assert not grown, "render читает настройки установки — значение приходит аргументом:\n" + grown
    assert not slack, slack


def test_writes_into_render_modules_from_outside_only_go_down():
    grown, slack = total_problems(outside_writes(product_trees()), OUTSIDE_WRITES)
    assert not grown, ("в модуль render пишут снаружи — состояние, которого нет в его аргументах; "
                       "значение даёт вызывающий:\n" + grown)
    assert not slack, slack


def test_the_rule_of_being_online_does_not_live_in_render():
    """Правило «на связи» и его порог — у модуля трафика агента; форматтер получает ответ аргументом."""
    assert online_rule(product_trees()) == []


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_a_planted_injected_name():
    trees = planted(awgbot__render__x__a="from typing import Any\nimport typing\n"
                                         "settings: Any = None\n"
                                         "if True:\n    late: typing.Any = None\n"
                                         "class C:\n    field: Any = None\n"
                                         "def f():\n    local: Any = None\n"
                                         "cache: dict[str, int] | None = None\n",
                    awgbot__bot__b="from typing import Any\nx: Any = None\n")
    assert [(p.line, p.what) for p in injected_names(trees)] == [(3, "settings"), (5, "late")]


def test_the_guard_sees_planted_imports_of_the_settings():
    trees = planted(awgbot__render__a="from awgbot.common import config\nimport awgbot.common.settings as s\n"
                                      "from awgbot.common import clock\n"
                                      "def f():\n    from awgbot.common.settings import get_int\n",
                    awgbot__bot__b="from awgbot.common import config\n")
    assert [(p.line, p.what) for p in settings_imports(trees)] == [
        (1, "awgbot.common.config"), (2, "awgbot.common.settings"), (5, "awgbot.common.settings.get_int")]


def test_the_guard_sees_planted_writes_of_every_form():
    trees = planted(awgbot__util__a="from awgbot.render import timeutil as _same\n"
                                    "from awgbot.render.timeutil import awg\n"
                                    "import awgbot.render.textfmt as fmt\n"
                                    "from awgbot.util import timeutil as old\n"
                                    "_same.TZ = 1\n"
                                    "awg.settings = 2\n"
                                    "fmt.LIMIT, other = 3, 4\n"
                                    "def late():\n    setattr(old, 'TZ', 5)\n    old.now: int = 6\n",
                    awgbot__render__b="from awgbot.render import timeutil as pkg\npkg.TZ = 1\n")
    assert [(p.line, p.what) for p in outside_writes(trees)] == [
        (5, "_same.TZ"), (6, "awg.settings"), (7, "fmt.LIMIT"), (9, "old.TZ"), (10, "old.now")]


def test_reading_a_render_module_and_writing_ones_own_object_are_not_writes():
    trees = planted(awgbot__bot__a="from awgbot.render import timeutil\nfrom awgbot.render.timeutil import now\n"
                                   "import awgbot.common.clock as clock\n"
                                   "zone = timeutil.TZ\nclock.TZ = zone\n"
                                   "class C:\n    def f(self):\n        self.timeutil = timeutil\n")
    assert outside_writes(trees) == []


def test_the_guard_sees_a_planted_rule_of_being_online():
    trees = planted(awgbot__render__a="def handshake_is_online(ts):\n    return bool(ts)\n"
                                      "def fmt(conf):\n    return conf.get_int('app.online_handshake_seconds', 300)\n",
                    awgbot__agent__b="def handshake_is_online(ts):\n    return bool(ts)\n")
    assert [(p.line, p.what) for p in online_rule(trees)] == [
        (1, "handshake_is_online"), (4, "app.online_handshake_seconds")]
