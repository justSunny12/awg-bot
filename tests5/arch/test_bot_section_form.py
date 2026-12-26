"""Форма разделов бота — по тексту модулей, у каждого раздела (каталог `bot/handlers/<роль>/<раздел>/` или,
у раздела нескольких ролей, `bot/handlers/<раздел>/`, и
одноимённые `bot/keyboards/<раздел>/`, `render/<раздел>/`):

- тройка: модуль экрана берёт из клавиатур и слов раздела только одноимённый модуль и модули предмета (модуль
  предмета — тот, у которого нет одноимённого обработчика ни у одной роли раздела); из соседних обработчиков — `common`, `notify` и
  сборщики целей (`parts`, `issue`); чужой `<раздел>/common.py` не импортирует никто вне раздела;
- клавиатура экрана без параметра «контекст» (`ctx`, `context`, `mode`); ни одна функция клавиатур раздела не
  сравнивает свой параметр со строкой;
- всплывашка «объекта нет» (`Toast.no_profile`, `.no_device`, `.no_slot_device`, `.no_slot`) — только в `common.py` раздела;
- одно имя — одно место: константа модуля с тем же именем и тем же значением не повторяется в двух модулях раздела.

Цена ошибки: слова экрана ищутся не там, где экран; правка общего меняет один экран из двух; клавиатура держит
ветку чужого экрана; таблица «объекта нет» расходится между экранами; копия константы расходится с оригиналом.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

from tests5.kit.arch import ROOT, product_trees
from tests5.kit.arch.sections import SHARED, Section, mods, screens_by_name, sections

GONE = frozenset({"no_profile", "no_device", "no_slot_device", "no_slot"})
CONTEXT = frozenset({"ctx", "context", "mode"})
TARGETS = frozenset({"parts", "issue"})               # сборщики экранов-целей


def _files(s: Section) -> Iterator[tuple[str, Path, ast.Module]]:
    for kind, d in s.packs.items():
        for f in mods(d):
            yield kind, f, ast.parse(f.read_text())


def _imports(tree: ast.Module) -> Iterator[tuple[str, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                yield node.module, a.name
        elif isinstance(node, ast.Import):
            for a in node.names:
                yield a.name, ""


def triad(root: Path) -> list[str]:
    out = []
    named = screens_by_name(root)
    for s in sections(root):
        screens = named[s.name]
        for kind, f, tree in _files(s):
            where, x = f.relative_to(root), f.stem
            for mod, name in _imports(tree):
                for pack, pf in s.prefix.items():
                    if mod == pf:
                        target = name
                    elif mod.startswith(pf + "."):
                        target = mod[len(pf) + 1:].split(".")[0]
                    else:
                        continue
                    if pack in ("k", "r"):
                        if target != x and target in screens:
                            out.append(f"{where}: берёт {pf}.{target} — модуль чужого экрана")
                    elif target not in SHARED and target != x:
                        if mod != pf and name not in TARGETS:
                            out.append(f"{where}: из соседа {target} берёт {name}")
                        elif mod == pf and kind == "h":
                            used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                                    and isinstance(n.value, ast.Name) and n.value.id == target}
                            bad = used - TARGETS - {"make_router"}
                            if bad:
                                out.append(f"{where}: из соседа {target} берёт {sorted(bad)}")
    return out


def foreign_common(root: Path) -> list[str]:
    # импорты каждого файла продукта — одним проходом на все разделы (у дерева репозитория — общий разбор процесса)
    trees = product_trees() if root == ROOT else {
        f.relative_to(root).as_posix(): ast.parse(f.read_text()) for f in sorted((root / "awgbot").rglob("*.py"))}
    found = [(root / rel, list(_imports(tree))) for rel, tree in trees.items()]
    out = []
    for s in sections(root):
        mine = s.prefix["h"]
        for f, imports in found:
            if f.is_relative_to(s.packs["h"]):
                continue
            for mod, name in imports:
                if mod == f"{mine}.common" or (mod == mine and name == "common"):
                    out.append(f"{f.relative_to(root)}: берёт {mine}.common")
    return out


def keyboards(root: Path) -> list[str]:
    out = []
    for s in sections(root):
        for f in mods(s.packs["k"]):
            tree = ast.parse(f.read_text())
            for fn in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
                params = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
                if f.stem in s.handlers and params & CONTEXT:
                    out.append(f"{f.relative_to(root)}: {fn.name} с параметром контекста")
                for c in ast.walk(fn):
                    if (isinstance(c, ast.Compare) and isinstance(c.left, ast.Name) and c.left.id in params
                            and any(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in c.comparators)):
                        out.append(f"{f.relative_to(root)}:{c.lineno}: {fn.name} сравнивает параметр со строкой")
    return out


def gone_toasts(root: Path) -> list[str]:
    out = []
    for s in sections(root):
        for f in mods(s.packs["h"]):
            if f.stem == "common":
                continue
            for n in ast.walk(ast.parse(f.read_text())):
                if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "Toast"
                        and n.attr in GONE):
                    out.append(f"{f.relative_to(root)}:{n.lineno}: Toast.{n.attr} вне common")
    return out


def copies(root: Path) -> list[str]:
    out = []
    for s in sections(root):
        seen: dict[tuple[str, str], list[str]] = {}
        for _, f, tree in _files(s):
            for n in tree.body:
                target, value = None, None
                if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                    target, value = n.targets[0].id, n.value
                elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None:
                    target, value = n.target.id, n.value
                if target and value is not None and target.isupper():
                    seen.setdefault((target, ast.dump(value)), []).append(str(f.relative_to(root)))
        out += [f"{name} повторена: {where}" for (name, _), where in sorted(seen.items()) if len(where) > 1]
    return out


def test_the_profiles_section_is_seen():
    assert any((s.role, s.name) == ("admin", "profiles") and s.screens and mods(s.packs["k"])
               and mods(s.packs["r"]) for s in sections(ROOT))


def test_a_screen_takes_its_own_words_and_keyboards_and_the_subject_s_only():
    assert triad(ROOT) == []


def test_the_common_helpers_of_a_section_stay_in_it():
    assert foreign_common(ROOT) == []


def test_a_screen_keyboard_has_no_context_and_no_branch_on_a_string():
    assert keyboards(ROOT) == []


def test_the_toast_of_a_gone_object_is_only_in_common():
    assert gone_toasts(ROOT) == []


def test_one_name_has_one_place_in_a_section():
    assert copies(ROOT) == []


def test_a_module_with_a_screen_of_another_role_is_not_a_subject_module(tmp_path):
    """Раздел общий у ролей: модуль, у которого обработчик есть только у второй роли, — экран, а не предмет."""
    for role in ("admin", "client"):
        (tmp_path / "awgbot/bot/handlers" / role / "devices").mkdir(parents=True)
    (tmp_path / "awgbot/bot/handlers/client/devices/mine.py").write_text("")
    (tmp_path / "awgbot/bot/handlers/admin/devices/card.py").write_text(
        "from awgbot.bot.keyboards.devices import mine\nfrom awgbot.render.devices import terms\n")
    for pack in ("awgbot/bot/keyboards/devices", "awgbot/render/devices"):
        (tmp_path / pack).mkdir(parents=True)
        for m in ("mine", "terms", "card"):
            (tmp_path / pack / f"{m}.py").write_text("")
    assert triad(tmp_path) == ["awgbot/bot/handlers/admin/devices/card.py: берёт awgbot.bot.keyboards.devices.mine — "
                               "модуль чужого экрана"]


def test_the_common_helpers_guard_sees_a_planted_import_of_another_section_s_common(tmp_path):
    """Сторож без самопроверки зелёный и тогда, когда ничего не видит: подложенный импорт чужого `common` — обеими
    формами — назван, свой `common` внутри раздела — нет."""
    for sec in ("devices", "profiles"):
        d = tmp_path / "awgbot/bot/handlers/admin" / sec
        d.mkdir(parents=True)
        (d / "common.py").write_text("")
    (tmp_path / "awgbot/bot/handlers/admin/devices/card.py").write_text(
        "from awgbot.bot.handlers.admin.devices import common\n")
    (tmp_path / "awgbot/bot/handlers/admin/profiles/card.py").write_text(
        "from awgbot.bot.handlers.admin.devices import common\nimport awgbot.bot.handlers.admin.devices.common\n")
    assert foreign_common(tmp_path) == [
        "awgbot/bot/handlers/admin/profiles/card.py: берёт awgbot.bot.handlers.admin.devices.common"] * 2
