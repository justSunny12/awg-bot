"""Форма разделов бота — по тексту модулей, у каждого раздела (каталог `bot/handlers/<роль>/<раздел>/` и
одноимённые `bot/keyboards/<раздел>/`, `render/<раздел>/`):

- тройка: модуль экрана берёт из клавиатур и слов раздела только одноимённый модуль и модули предмета (модуль
  предмета — тот, у которого нет одноимённого обработчика); из соседних обработчиков — `common`, `notify` и
  сборщики целей (`parts`, `issue`); чужой `<раздел>/common.py` не импортирует никто вне раздела;
- клавиатура экрана без параметра «контекст» (`ctx`, `context`, `mode`); ни одна функция клавиатур раздела не
  сравнивает свой параметр со строкой;
- всплывашка «объекта нет» (`Toast.no_profile`, `.no_device`, `.no_slot_device`) — только в `common.py` раздела;
- одно имя — одно место: константа модуля с тем же именем и тем же значением не повторяется в двух модулях раздела.

Цена ошибки: слова экрана ищутся не там, где экран; правка общего меняет один экран из двух; клавиатура держит
ветку чужого экрана; таблица «объекта нет» расходится между экранами; копия константы расходится с оригиналом.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from tests5.kit.arch import ROOT

GONE = frozenset({"no_profile", "no_device", "no_slot_device"})
CONTEXT = frozenset({"ctx", "context", "mode"})
SHARED = frozenset({"common", "notify"})            # помощники раздела: не экраны
TARGETS = frozenset({"parts", "issue"})               # сборщики экранов-целей


@dataclass(frozen=True)
class Section:
    role: str
    name: str
    packs: dict[str, Path]                            # h — обработчики, k — клавиатуры, r — слова
    prefix: dict[str, str]

    @property
    def handlers(self) -> set[str]:
        return {f.stem for f in _mods(self.packs["h"])}

    @property
    def screens(self) -> set[str]:
        return self.handlers - SHARED


def _mods(d: Path) -> list[Path]:
    return sorted(f for f in d.glob("*.py") if f.stem != "__init__") if d.is_dir() else []


def sections(root: Path) -> Iterator[Section]:
    top = root / "awgbot/bot/handlers"
    for role in sorted(p for p in top.iterdir() if p.is_dir() and p.name != "__pycache__"):
        for sec in sorted(p for p in role.iterdir() if p.is_dir() and p.name != "__pycache__"):
            yield Section(role.name, sec.name,
                          {"h": sec, "k": root / "awgbot/bot/keyboards" / sec.name, "r": root / "awgbot/render" / sec.name},
                          {"h": f"awgbot.bot.handlers.{role.name}.{sec.name}", "k": f"awgbot.bot.keyboards.{sec.name}",
                           "r": f"awgbot.render.{sec.name}"})


def _files(s: Section) -> Iterator[tuple[str, Path, ast.Module]]:
    for kind, d in s.packs.items():
        for f in _mods(d):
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
    for s in sections(root):
        screens = s.screens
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
    out = []
    for s in sections(root):
        mine = s.prefix["h"]
        for f in sorted((root / "awgbot").rglob("*.py")):
            if f.is_relative_to(s.packs["h"]):
                continue
            for mod, name in _imports(ast.parse(f.read_text())):
                if mod == f"{mine}.common" or (mod == mine and name == "common"):
                    out.append(f"{f.relative_to(root)}: берёт {mine}.common")
    return out


def keyboards(root: Path) -> list[str]:
    out = []
    for s in sections(root):
        for f in _mods(s.packs["k"]):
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
        for f in _mods(s.packs["h"]):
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
    assert any((s.role, s.name) == ("admin", "profiles") and s.screens and _mods(s.packs["k"])
               and _mods(s.packs["r"]) for s in sections(ROOT))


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
