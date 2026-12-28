"""Свой выпуск модули `awgbot/` читают атрибутом `awgbot.proto.release`, а не своей копией.

Цена ошибки: `from awgbot.proto.release import VERSION` связывает значение в момент первого импорта модуля.
Подмена выпуска в тесте («встал новый выпуск») до такой копии не доходит, а модуль, впервые загруженный посреди
подмены, держит чужой выпуск во всех следующих тестах процесса: исход теста зависит от того, кто шёл перед ним.
Копия по имени, присваивание на уровне модуля или класса и значение по умолчанию у параметра — одна и та же
копия; читается только `release.VERSION` / `release.LINE` в момент надобности.

Последний тест — сам случай утечки: стенд копий подменяет выпуск, и в том же процессе после него идут тесты
обновлений, сверяющие свою версию; порядок файлов — тот, при котором копии по имени роняли обновления.
"""
from __future__ import annotations

import ast
import os
import pathlib
import subprocess
import sys

import pytest

from tests5.kit.arch import parsed

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]
MODULE = "awgbot.proto.release"
NAMES = frozenset({"VERSION", "LINE"})


def _module_of(root: pathlib.Path, path: pathlib.Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _absolute(node: ast.ImportFrom, here: str, package: bool) -> str:
    if not node.level:
        return node.module or ""
    base = here.split(".") if package else here.split(".")[:-1]
    base = base[:len(base) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def _aliases(tree: ast.Module, here: str, package: bool) -> set[str]:
    """Имена, под которыми модуль видит сам `awgbot.proto.release`."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and _absolute(node, here, package) == "awgbot.proto":
            out |= {a.asname or a.name for a in node.names if a.name == "release"}
        elif isinstance(node, ast.Import):
            out |= {a.asname for a in node.names if a.name == MODULE and a.asname}
    return out


def _reads(value: ast.AST | None, aliases: set[str]) -> bool:
    return value is not None and any(
        isinstance(n, ast.Attribute) and n.attr in NAMES and isinstance(n.value, ast.Name) and n.value.id in aliases
        for n in ast.walk(value))


def copies(root: pathlib.Path, path: pathlib.Path) -> list[str]:
    """Копии выпуска в файле `path` дерева `root`: строки «файл:строка: какая копия»."""
    tree = parsed(path.read_text(encoding="utf-8"))
    here, package = _module_of(root, path), path.name == "__init__.py"
    if here == MODULE:
        return []
    aliases = _aliases(tree, here, package)
    where = path.relative_to(root)
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and _absolute(node, here, package) == MODULE:
            names = sorted(a.name for a in node.names if a.name in NAMES or a.name == "*")
            if names:
                out.append(f"{where}:{node.lineno}: импорт по имени {', '.join(names)}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for d in [*node.args.defaults, *node.args.kw_defaults]:
                if d is not None and _reads(d, aliases):
                    out.append(f"{where}:{d.lineno}: значение по умолчанию из выпуска")
    for body in [tree.body] + [n.body for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
        for stmt in body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and _reads(stmt.value, aliases):
                out.append(f"{where}:{stmt.lineno}: копия присваиванием")
    return out


def test_no_module_keeps_its_own_copy_of_the_release():
    found = [c for p in sorted((ROOT / "awgbot").rglob("*.py")) for c in copies(ROOT, p)]
    assert not found, "копии выпуска вместо `release.VERSION` / `release.LINE`:\n" + "\n".join(found)


@pytest.mark.parametrize("src, bad", [
    ("from awgbot.proto.release import VERSION\n", True),
    ("from awgbot.proto.release import LINE as OWN\n", True),
    ("from awgbot.proto.release import *\n", True),
    ("from ...proto.release import VERSION\n", True),
    ("from awgbot.proto import release\nV = release.VERSION\n", True),
    ("from awgbot.proto import release as r\nclass A:\n    L: str = r.LINE\n", True),
    ("from awgbot.proto import release\ndef f(v=release.VERSION):\n    return v\n", True),
    ("import awgbot.proto.release as r\nX = (r.LINE,)\n", True),
    ("from awgbot.proto import release\ndef f():\n    return release.VERSION\n", False),
    ("from awgbot.proto.release import __all__\n", False),
], ids=["name", "alias", "star", "relative", "module-assign", "class-assign", "default", "import-as", "read-in-call",
        "other-name"])
def test_the_guard_sees_every_form_of_a_copy(tmp_path, src, bad):
    pkg = tmp_path / "awgbot" / "agent" / "part"
    pkg.mkdir(parents=True)
    (pkg / "mod.py").write_text(src, encoding="utf-8")
    assert bool(copies(tmp_path, pkg / "mod.py")) is bad


def test_a_release_set_by_the_backups_stand_does_not_outlive_its_test():
    """Пара файлов в порядке, при котором копия по имени роняла обновления. Прогон целых каталогов копий, обновлений и
    обновлений шлюза тем же процессом ловил ту же копию (они идут и в обычном прогоне), а копию в модуле, который
    грузят только они, ловит статический сторож выше — по любой из форм копии."""
    files = ["tests5/service/backups/test_ticks.py", "tests5/service/updates/test_apply.py"]
    r = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n0", "-q", *files],
                       cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
