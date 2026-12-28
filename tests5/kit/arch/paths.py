"""Корень репозитория, имена модулей и разобранные деревья продукта и набора `tests5`."""
from __future__ import annotations

import ast
import functools
import re
import typing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PKG = ROOT / "awgbot"

def _is_module(name: str, root: Path) -> bool:
    base = root.joinpath(*name.split("."))
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()

# ── имена модулей ───────────────────────────────────────────────────────────

def module_name(path: Path, root: Path = ROOT) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_of(path: Path, root: Path = ROOT) -> str:
    mod = module_name(path, root)
    return mod if path.name == "__init__.py" else mod.rpartition(".")[0]


def _relative(pkg: str, level: int, module: str | None) -> str:
    base = pkg.split(".") if pkg else []
    if level > 1:
        base = base[:len(base) - (level - 1)]
    return ".".join(base + ([module] if module else []))


def data_lines(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]

CYRILLIC = re.compile("[А-Яа-яЁё]")

PRODUCT_MIN = 1000                              # файлов продукта в обходе; меньше — обход смотрит не туда


@functools.lru_cache(maxsize=1)
def _product_texts() -> dict[str, ast.Module | None]:
    """Текст каждого файла `awgbot/**` и `tools/**` → его дерево; `None` — ещё не разобран. Пустой или обрезанный
    обход — провал здесь: иначе сторож над ним был бы зелёным, ничего не посмотрев."""
    files = [p for top in (PKG, ROOT / "tools") for p in sorted(top.rglob("*.py"))]
    assert len(files) >= PRODUCT_MIN, f"обход продукта видит {len(files)} файлов — сторожа смотрят не туда"
    return {p.read_text(encoding="utf-8"): None for p in files}


def parsed(src: str) -> ast.Module:
    """Дерево текста файла. Файл продукта разбирается один раз на процесс прогона, и дерево у сторожей общее: оно
    только для чтения (кто помечает узлы, разбирает своё — `reasons.bad_reasons`). Память — по тексту, а не по пути:
    правленый или подложенный текст чужого дерева не получит. Прочие тексты — образцы самопроверок и файлы `tests5` —
    разбираются каждый раз: деревья набора (сотни мегабайт) процессу держать незачем."""
    known = _product_texts()
    if src not in known:
        return ast.parse(src)
    tree = known[src]
    if tree is None:
        tree = known[src] = ast.parse(src)
    return tree


@functools.lru_cache(maxsize=1)
def product_trees() -> dict[str, ast.Module]:
    """Разобранные файлы `awgbot/**` — один раз на процесс прогона: «путь от корня → дерево»."""
    return {p.relative_to(ROOT).as_posix(): parsed(p.read_text(encoding="utf-8"))
            for p in sorted(PKG.rglob("*.py"))}


def planted(**files: str) -> dict[str, ast.Module]:
    """Подложенные тексты вместо дерева продукта: имя аргумента — путь, где `__` стоит
    на месте `/` (`awgbot__agent__x__a="…"` → `awgbot/agent/x/a.py`; файл пакета —
    `awgbot__agent__x____init__` → `awgbot/agent/x/__init__.py`)."""
    return {name.replace("____init__", "\0").replace("__", "/").replace("\0", "/__init__") + ".py": ast.parse(src)
            for name, src in files.items()}

@functools.lru_cache(maxsize=1)
def suite_trees() -> dict[str, ast.Module]:
    """Разобранные файлы `tests5/**` — так же, как `product_trees()`. Имя не на «test»: импортированное
    в модуль теста, оно собралось бы прогоном как тест."""
    return {p.relative_to(ROOT).as_posix(): ast.parse(p.read_text(encoding="utf-8"))
            for p in sorted((ROOT / "tests5").rglob("*.py"))}


def module_of(rel: str) -> str:
    """Имя модуля по пути от корня репозитория: `awgbot/x/__init__.py` → `awgbot.x`."""
    return rel.removesuffix(".py").replace("/", ".").removesuffix(".__init__")


def _package_of(rel: str) -> str:
    mod = module_of(rel)
    return mod if rel.endswith("__init__.py") else mod.rpartition(".")[0]

def group_of(rel: str, depth: int = 3) -> str:
    """Подпакет файла глубиной `depth` (`awgbot/agent/gw`); файл прямо в пакете —
    `…/(корень)`."""
    bits = rel.split("/")
    return "/".join(bits[:depth]) if len(bits) > depth else "/".join(bits[:depth - 1]) + "/(корень)"

def _is_product(trees: typing.Mapping[str, ast.Module]) -> bool:
    """Набор — дерево продукта (а оно уже разобрано: ради вопроса его не разбирают)."""
    return product_trees.cache_info().currsize > 0 and trees is product_trees()
