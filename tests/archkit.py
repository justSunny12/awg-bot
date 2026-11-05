"""Помощники сторожей архитектуры (tests/unit/test_arch_*.py).

Здесь три вещи, нужные больше чем одному сторожу:
- разбор импортов файла: на любом уровне вложенности, относительные — от
  пакета файла, `importlib.import_module("…")` и `__import__("…")` со
  строковым литералом;
- правила направления импортов между частями;
- образец значения любого допустимого типа провода — для кругового прохода
  сигнатур `Api` через кодек.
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

# ── импорты ─────────────────────────────────────────────────────────────────


class Imp(NamedTuple):
    line: int
    target: str


def module_name(path: Path, root: Path = ROOT) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _is_module(name: str, root: Path) -> bool:
    base = root.joinpath(*name.split("."))
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _dynamic(node: ast.Call) -> str | None:
    """Имя из `import_module("…")` / `importlib.import_module("…")` / `__import__("…")`."""
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
    if name not in ("import_module", "__import__") or not node.args:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value:
        return arg.value
    return None


def _relative(pkg: str, level: int, module: str | None) -> str:
    base = pkg.split(".") if pkg else []
    if level > 1:
        base = base[:len(base) - (level - 1)]
    return ".".join(base + ([module] if module else []))


def imports(path: Path, src: str | None = None, *, root: Path = ROOT) -> list[Imp]:
    """Каждый импорт файла: строка и импортируемый модуль. `from X import a`
    даёт `X.a`, если `a` — модуль в дереве `root`, иначе `X`."""
    src = path.read_text(encoding="utf-8") if src is None else src
    mod = module_name(path, root)
    pkg = mod if path.name == "__init__.py" else mod.rpartition(".")[0]
    out: list[Imp] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            out.extend(Imp(node.lineno, a.name) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
            for a in node.names:
                sub = f"{head}.{a.name}"
                out.append(Imp(node.lineno, sub if a.name != "*" and _is_module(sub, root) else head))
        elif isinstance(node, ast.Call):
            name = _dynamic(node)
            if name is not None:
                out.append(Imp(node.lineno, _relative(pkg, 1, name.lstrip(".")) if name.startswith(".")
                               else name))
    return out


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
# бот из агента вправе импортировать только договор модуля: `agent.<модуль>.api` (сигнатуры
# операций для заглушки) и `agent.<модуль>.model` (типы) — чтобы не описывать их второй раз
BOT_FROM_AGENT = frozenset({"api", "model"})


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
        if part == "bot" and len(bits) > 3 and bits[1] == "agent" and bits[-1] in BOT_FROM_AGENT:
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
