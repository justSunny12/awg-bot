"""Импорты файла под границей `wanted` — по уже разобранному дереву, без диска."""
from __future__ import annotations

import ast
import typing
from typing import NamedTuple

from .paths import _package_of, _relative, module_of


# ── импорты: прямые, отложенные, строкой, цепочкой атрибутов ────────────────
# Растяжка против привычки, а не барьер: `getattr(модуль, "…")` и имя, собранное из
# частей, не ловятся. Зато импорт в теле функции и под `if TYPE_CHECKING:` ловится тем
# же обходом, что и верхний: граница, которую обходят отложенным импортом, не граница.

class Known(NamedTuple):
    """Что лежит в разбираемом дереве: модули-файлы и пакеты (каталог с `__init__.py` или без него)."""
    modules: frozenset[str]
    packages: frozenset[str]


def known_of(paths: typing.Iterable[str]) -> Known:
    mods = frozenset(module_of(p) for p in paths if p.endswith(".py"))
    pkgs = {m.rpartition(".")[0] for m in mods if "." in m}
    for m in list(pkgs):
        while "." in m:
            m = m.rpartition(".")[0]
            pkgs.add(m)
    return Known(mods, frozenset(pkgs | {module_of(p) for p in paths if p.endswith("__init__.py")}))


class Imp(NamedTuple):
    line: int
    target: str
    how: str          # "import" | "from" | "строкой" | "цепочкой"


_BY_NAME = frozenset({"import_module", "__import__", "importorskip"})
_BY_PATCH = frozenset({"setattr", "delattr", "patch"})


def _from_target(head: str, name: str, known: Known, wanted: typing.Callable[[str], bool]) -> str:
    """Цель `from head import name`: подмодуль, если он есть; имя из модуля-файла — сам модуль.
    Имя из пакета, которого подмодуля нет, — подмодуль, когда он под границей, а пакет нет: так
    ловится будущий корень (`from awgbot.agent.roles import gw_extra` до появления файла `roles/gw_extra.py`)."""
    sub = f"{head}.{name}"
    if name == "*":
        return head
    if sub in known.modules:
        return sub
    if head not in known.modules and head not in known.packages:
        return sub                                        # подложенный или будущий пакет
    if head in known.packages:
        return sub if wanted(sub) and not wanted(head) else head
    return head                                           # имя из модуля-файла — его атрибут


def _trim(name: str, known: Known, wanted: typing.Callable[[str], bool]) -> str:
    """Имя с хвостом атрибутов → самый длинный модуль дерева, ещё лежащий под границей."""
    bits = name.split(".")
    for n in range(len(bits), 0, -1):
        cand = ".".join(bits[:n])
        if cand in known.modules and wanted(cand):
            return cand
    return name


def _literal(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _by_name(call: ast.Call, fname: str, pkg: str) -> str | None:
    kw = {k.arg: k.value for k in call.keywords if k.arg}
    lit = _literal(call.args[0] if call.args else kw.get("name", kw.get("modname")))
    if lit is None or not lit.startswith("."):
        return lit
    base = _literal(kw.get("package"))
    if base is None and fname == "import_module" and len(call.args) > 1:
        base = _literal(call.args[1])
    rest = lit.lstrip(".")
    return _relative(base if base is not None else pkg, len(lit) - len(rest), rest or None)


def imports_of(rel: str, tree: ast.Module, known: Known, wanted: typing.Callable[[str], bool]) -> list[Imp]:
    """Импорты файла `rel`, цель которых `wanted`: `import`, `from … import` (относительный — от пакета
    файла), строкой (`import_module`, `__import__`, `importorskip`; `setattr`, `delattr`, `patch` с
    литералом на `awgbot.`) и цепочкой атрибутов от имени, связанного импортом. Прочие строки — не импорт."""
    pkg = _package_of(rel)
    nodes = list(ast.walk(tree))
    out: list[Imp] = []
    bound: dict[str, str] = {}
    for n in nodes:
        if isinstance(n, ast.Import):
            for a in n.names:
                out.append(Imp(n.lineno, a.name, "import"))
                top = a.name.split(".")[0]
                bound[a.asname or top] = a.name if a.asname else top
        elif isinstance(n, ast.ImportFrom):
            head = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
            for a in n.names:
                out.append(Imp(n.lineno, _from_target(head, a.name, known, wanted), "from"))
                if a.name != "*":
                    bound[a.asname or a.name] = f"{head}.{a.name}"
        elif isinstance(n, ast.Call):
            f = n.func
            fname = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            if fname in _BY_NAME:
                target = _by_name(n, fname, pkg)
                if target:
                    out.append(Imp(n.lineno, target, "строкой"))
            elif fname in _BY_PATCH and n.args:
                lit = _literal(n.args[0])
                if lit is not None and lit.startswith("awgbot."):
                    out.append(Imp(n.lineno, _trim(lit, known, wanted), "строкой"))
    hits = [i for i in out if wanted(i.target)]
    inner = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    for n in nodes:
        if not isinstance(n, ast.Attribute) or id(n) in inner:
            continue
        attrs: list[str] = []
        cur: ast.expr = n
        while isinstance(cur, ast.Attribute):
            attrs.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name) and cur.id in bound:
            full = ".".join([bound[cur.id], *reversed(attrs)])
            if wanted(full) and not wanted(bound[cur.id]):
                hits.append(Imp(n.lineno, _trim(full, known, wanted), "цепочкой"))
    return hits
