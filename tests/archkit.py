"""Помощники сторожей архитектуры (tests/unit/test_arch_*.py).

Здесь то, что нужно больше чем одному сторожу:
- разбор импортов файла: на любом уровне вложенности, относительные — от
  пакета файла, `importlib.import_module("…")` / `__import__("…")` со
  строковым литералом (позиционно и по имени, относительное имя — от
  названного пакета);
- динамические приёмы, запрещённые в новых модулях (нелитеральный импорт,
  `eval`/`exec`, `runpy`, загрузка по пути, запись в `sys.modules`);
- правила направления импортов между частями и договора модулей агента;
- перечень модулей на начало переезда (кому положено наследие);
- образец значения любого допустимого типа провода — для кругового прохода
  через кодек.
"""
from __future__ import annotations

import ast
import dataclasses
import enum
import sys
import types as _types
import typing
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple, Union, get_args, get_origin

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "awgbot"
START = ROOT / "tests" / "fixtures" / "arch_modules_at_start.txt"

# ── импорты ─────────────────────────────────────────────────────────────────


class Imp(NamedTuple):
    line: int
    target: str


def module_name(path: Path, root: Path = ROOT) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_of(path: Path, root: Path = ROOT) -> str:
    mod = module_name(path, root)
    return mod if path.name == "__init__.py" else mod.rpartition(".")[0]


def _is_module(name: str, root: Path) -> bool:
    base = root.joinpath(*name.split("."))
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


_IMPORTERS = ("import_module", "__import__")


def _arg(node: ast.Call, index: int, keyword: str) -> ast.expr | None:
    if len(node.args) > index:
        return node.args[index]
    return next((k.value for k in node.keywords if k.arg == keyword), None)


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value:
        return node.value
    return None


def _relative(pkg: str, level: int, module: str | None) -> str:
    base = pkg.split(".") if pkg else []
    if level > 1:
        base = base[:len(base) - (level - 1)]
    return ".".join(base + ([module] if module else []))


def _resolve_dotted(name: str, pkg: str) -> str:
    """`.store` / `..x.y` от пакета `pkg`, как это делает importlib."""
    level = len(name) - len(name.lstrip("."))
    return _relative(pkg, level, name[level:] or None)


def _dynamic(node: ast.Call, file_pkg: str) -> str | None:
    """Имя из `import_module(name, package)` / `__import__(name)` со строковыми
    литералами — позиционно или по имени. Относительное имя разрешается от
    названного пакета (`package=`), без него — от пакета файла."""
    if _call_name(node) not in _IMPORTERS:
        return None
    name = _literal(_arg(node, 0, "name"))
    if name is None:
        return None
    if not name.startswith("."):
        return name
    pkg_node = _arg(node, 1, "package") if _call_name(node) == "import_module" else None
    pkg = _literal(pkg_node) if pkg_node is not None else file_pkg
    return _resolve_dotted(name, pkg) if pkg is not None else None


def imports(path: Path, src: str | None = None, *, root: Path = ROOT) -> list[Imp]:
    """Каждый импорт файла: строка и импортируемый модуль. `from X import a`
    даёт `X.a`, если `a` — модуль в дереве `root`, иначе `X`."""
    src = path.read_text(encoding="utf-8") if src is None else src
    pkg = package_of(path, root)
    out: list[Imp] = []
    for node in ast.walk(ast.parse(src)):
        out.extend(_node_imports(node, pkg, root))
    return out


def _node_imports(node: ast.AST, pkg: str, root: Path) -> list[Imp]:
    if isinstance(node, ast.Import):
        return [Imp(node.lineno, a.name) for a in node.names]
    if isinstance(node, ast.ImportFrom):
        head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
        out = []
        for a in node.names:
            sub = f"{head}.{a.name}"
            out.append(Imp(node.lineno, sub if a.name != "*" and _is_module(sub, root) else head))
        return out
    if isinstance(node, ast.Call):
        name = _dynamic(node, pkg)
        if name is not None:
            return [Imp(node.lineno, name)]
    return []


def _is_sys_modules(node: ast.expr) -> bool:
    return (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute)
            and node.value.attr == "modules" and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "sys")


def dynamic_tricks(path: Path, src: str | None = None) -> list[str]:
    """«строка: приём» каждого динамического импорта или исполнения кода в файле:
    `import_module`/`__import__` не литералом, `eval`/`exec`, `runpy.run_module`/
    `run_path`, `importlib.util.spec_from_file_location`, запись в `sys.modules[…]`."""
    src = path.read_text(encoding="utf-8") if src is None else src
    out: list[str] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call):
            name = _call_name(node)
            if name in _IMPORTERS:
                pkg = _arg(node, 1, "package") if name == "import_module" else None
                if _literal(_arg(node, 0, "name")) is None or (pkg is not None and _literal(pkg) is None):
                    out.append(f"{node.lineno}: {name} не строковым литералом")
            elif name in ("eval", "exec") and isinstance(node.func, ast.Name):
                out.append(f"{node.lineno}: {name}")
            elif name in ("run_module", "run_path", "spec_from_file_location"):
                out.append(f"{node.lineno}: {name}")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(_is_sys_modules(t) for t in targets):
                out.append(f"{node.lineno}: запись в sys.modules")
    return out


def start_modules() -> frozenset[str]:
    """Модули на начало переезда: только им положено наследие."""
    return frozenset(ln.strip() for ln in START.read_text(encoding="utf-8").splitlines()
                     if ln.strip() and not ln.startswith("#"))


# ── направление ─────────────────────────────────────────────────────────────

# часть → части awgbot, которые ей можно импортировать
RULES: dict[str, frozenset[str]] = {
    "proto": frozenset({"proto", "common"}),
    "common": frozenset({"common"}),
    "render": frozenset({"proto", "common", "render"}),
    "core": frozenset({"proto", "common", "core"}),
    "agent": frozenset({"proto", "common", "render", "agent"}),
    "bot": frozenset({"proto", "common", "render", "bot"}),
}
# сторонние пакеты: в proto и core — ни одного, в common — только YAML
THIRD_PARTY: dict[str, frozenset[str] | None] = {
    "proto": frozenset(), "core": frozenset(), "common": frozenset({"yaml", "ruamel"}),
}
STDLIB = frozenset(sys.stdlib_module_names)
# бот из агента вправе импортировать только договор модуля: `agent.<модуль>….api` (сигнатуры
# операций для заглушки) и `….model` (типы) — чтобы не описывать их второй раз
BOT_FROM_AGENT = frozenset({"api", "model"})


def is_agent_contract(target: str, prefix: str = "awgbot") -> bool:
    """`<prefix>.agent.<сегмент>(.<сегмент>)*.{api,model}`: ни один сегмент не
    закрытый (`_…`), первый — не `kernel`."""
    bits = target.split(".")
    if len(bits) < 4 or bits[0] != prefix or bits[1] != "agent" or bits[-1] not in BOT_FROM_AGENT:
        return False
    middle = bits[2:-1]
    return middle[0] != "kernel" and not any(b.startswith("_") for b in middle)


def part_of(module: str) -> str:
    """Часть модуля `awgbot.<часть>.…`; файлы корня пакета — пустая строка."""
    bits = module.split(".")
    return bits[1] if len(bits) > 1 and bits[0] == "awgbot" else ""


def breaks(source: str, target: str) -> str | None:
    """Чем импорт `target` из модуля `source` нарушает направление; `None` — ничем."""
    part = part_of(source)
    top = target.split(".")[0]
    if top == "aiogram" and part != "bot":
        return "aiogram — только в awgbot/bot/"
    if part not in RULES:
        return None                                       # прежние пакеты и корень не ограничиваются
    if top == "awgbot":
        if target == "awgbot.__version__" and part == "common":
            return None                                   # номер версии — в корне пакета, вход к нему — common
        bits = target.split(".")
        if part == "bot" and is_agent_contract(target):
            return None                                   # типы и сигнатуры операций агента — боту можно
        dest = bits[1] if len(bits) > 1 else ""
        if dest not in RULES[part]:
            return f"{part} → {dest or 'awgbot'}: можно только {', '.join(sorted(RULES[part]))}"
        return None
    if top in STDLIB:
        return None
    allowed = THIRD_PARTY.get(part)
    if allowed is not None and top not in allowed:
        return f"{part}: сторонний пакет {top}"
    return None


# ── договор модуля агента ──────────────────────────────────────────────────

def _is_type_checking(test: ast.expr) -> bool:
    return ((isinstance(test, ast.Name) and test.id == "TYPE_CHECKING")
            or (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"))


def _import_time(body: list[ast.stmt]) -> typing.Iterator[ast.stmt]:
    """Операторы, исполняемые при импорте модуля: всё, кроме тел функций и
    ветки `if TYPE_CHECKING:`."""
    for st in body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        yield st
        if isinstance(st, ast.If):
            if not _is_type_checking(st.test):
                yield from _import_time(st.body)
            yield from _import_time(st.orelse)
        elif isinstance(st, (ast.Try, ast.TryStar)):
            yield from _import_time(st.body)
            for h in st.handlers:
                yield from _import_time(h.body)
            yield from _import_time(st.orelse)
            yield from _import_time(st.finalbody)
        elif isinstance(st, (ast.With, ast.For, ast.While, ast.ClassDef)):
            yield from _import_time(st.body)


def contract_imports(path: Path, src: str | None = None, *, root: Path = ROOT,
                     prefix: str = "awgbot") -> list[str]:
    """Импорты уровня модуля в `api.py`/`model.py` агента, которых договору нельзя:
    можно стандартную библиотеку, `proto`, `common` и чужие `api`/`model` агента."""
    src = path.read_text(encoding="utf-8") if src is None else src
    pkg = package_of(path, root)
    out = []
    compound = (ast.If, ast.Try, ast.TryStar, ast.With, ast.For, ast.While, ast.ClassDef)
    for st in _import_time(ast.parse(src).body):
        nodes = [st] if isinstance(st, compound + (ast.Import, ast.ImportFrom)) else list(ast.walk(st))
        for imp in (i for n in nodes for i in _node_imports(n, pkg, root)):
            top, *rest = imp.target.split(".")
            if top in STDLIB and top != prefix:
                continue
            if top == prefix and rest and rest[0] in ("proto", "common"):
                continue
            if is_agent_contract(imp.target, prefix):
                continue
            out.append(f"{imp.line}: {imp.target}")
    return out


# ── образцы типов провода ───────────────────────────────────────────────────

# годные значения псевдонимов словаря proto.types: форму проверяет кодек
def _shaped_samples() -> dict[object, object]:
    from awgbot.proto import types as t
    return {
        t.Moment: "2026-11-05T14:05:00+03:00",
        t.Bytes: 1536,
        t.Addr4: "10.8.0.2",
        t.Net4: "10.8.0.0/24",
        t.Port: 51820,
        t.WgKey: "A" * 43 + "=",
        t.IfName: "awg0",
        t.Actor: "cli:root",
        t.Fd: 0,
    }


class NoSample(TypeError):
    """Для типа не построить образец — значит, кодек его не примет."""


def sample(tp: Any, binding: dict[Any, Any] | None = None) -> Any:
    """Непустое годное значение типа `tp` (предел — по нижней границе)."""
    binding = binding or {}
    if isinstance(tp, typing.TypeVar):
        return sample(binding[tp], binding)
    if tp is bool:
        return True
    if tp is int:
        return 7
    if tp is str:
        return "абв"
    if tp is None or tp is type(None):
        return None
    shaped = _shaped_samples()
    if tp in shaped:
        return shaped[tp]
    origin = get_origin(tp)
    if origin is Annotated:
        from awgbot.proto.types import Max, Min
        base, *meta = get_args(tp)
        lo = next((m.n for m in meta if isinstance(m, Min)), None)
        hi = next((m.n for m in meta if isinstance(m, Max)), None)
        return _sized(base, lo, hi, binding)
    if origin is Literal:
        return get_args(tp)[0]
    if origin in (Union, _types.UnionType):
        rest = [a for a in get_args(tp) if a is not type(None)]
        return sample(rest[0], binding)
    if origin in (tuple, list):
        return _sized(tp, None, None, binding)
    if origin is dict:
        return {"ключ": sample(get_args(tp)[1], binding)}
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return next(iter(tp))
    target = origin if origin is not None else tp
    if isinstance(target, type) and dataclasses.is_dataclass(target):
        inner = dict(binding)
        inner.update(zip(getattr(target, "__parameters__", ()), get_args(tp)))
        hints = typing.get_type_hints(target, include_extras=True)
        return target(**{f.name: sample(hints[f.name], inner) for f in dataclasses.fields(target)})
    raise NoSample(f"нет образца для {tp!r}")


def _sized(tp: Any, lo: int | None, hi: int | None, binding: dict[Any, Any]) -> Any:
    origin = get_origin(tp)
    if origin in (tuple, list):
        n = lo if lo is not None else (1 if hi is None or hi >= 1 else 0)
        item = sample(get_args(tp)[0], binding)
        return origin(item for _ in range(n))
    if origin is dict:
        n = lo if lo is not None else 1
        item = sample(get_args(tp)[1], binding)
        return {f"k{i}": item for i in range(n)}
    if tp is int:
        return lo if lo is not None else (min(7, hi) if hi is not None else 7)
    if tp is str:
        n = lo if lo is not None else (min(3, hi) if hi is not None else 3)
        return "я" * n
    value = sample(tp, binding)                           # псевдоним с пределом: образец уже по форме
    size = value if isinstance(value, int) else len(value)
    if (lo is not None and size < lo) or (hi is not None and size > hi):
        raise NoSample(f"образец {value!r} вне предела [{lo}, {hi}]")
    return value
