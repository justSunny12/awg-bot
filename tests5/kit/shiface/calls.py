"""Сверка стыка: кто зовёт скрипты поставки — другие скрипты (по тексту) и служба хоста
(деревом Python её модулей): какими режимами и с каким окружением."""
from __future__ import annotations

import ast
import importlib
import re
import typing
from dataclasses import dataclass, field
from pathlib import Path

from tests5.kit import shhelpers as H

# корень — атрибутом пакета, а не своим именем: проба подменяет `tests5.kit.shiface.ROOT`
import tests5.kit.shiface as _pkg
from .script import NAME, UPPER, Views, lex


# ── вызовы в скриптах поставки ───────────────────────────────────────────────

@dataclass
class ShellCall:
    file: str
    line: int
    mode: str            # литерал режима, "" — без аргумента, иначе — как написано ("$sub")
    env: tuple[str, ...]  # переменные перед вызовом (`LINK_IF="$name" sh …`)


_RUNNER = r"(?<![\w./-])(?:sh|bash|exec|prev_zone_script)"
_ENV_PREFIX = r"((?:" + UPPER + r"=(?:\"[^\"]*\"|\S+)\s+)*)"
_ARG = r"(?:\s+(\"[^\"]*\"|'[^']*'|[^\s;&|)<>]+))?"


def shell_calls(rel: str, scripts: dict[str, str]) -> dict[str, list[ShellCall]]:
    """Вызовы скриптов поставки в файле `rel` (полный текст без комментариев):
    путь буквой (`sh /usr/local/sbin/X --m`, `bash "$INSTALL_DIR/install/X" m`)
    или переменной, которой присвоен путь к скрипту (`local zone=".../X"`,
    `bash "$zone" --m`). `scripts` — имя файла скрипта → ключ в данных."""
    text = (_pkg.ROOT / rel).read_text(encoding="utf-8")
    full = lex(text).full
    out: dict[str, list[ShellCall]] = {}
    alias: dict[str, str] = {}
    names = "|".join(re.escape(s) for s in sorted(scripts, key=len, reverse=True))
    assign = re.compile(r"(?:^|[\s;(])(?:local\s+|export\s+)?(" + NAME + r")=\"?[^\s\"]*/(" + names + r")\"?")
    chain = re.compile(r"(?:^|[\s;(])(?:local\s+|export\s+)?(" + NAME + r")=\"?\$\{?(" + NAME + r")\}?\"?(?=[\s;]|$)")
    for m in assign.finditer(full):
        alias[m.group(1)] = m.group(2)
    for _ in range(3):
        for m in chain.finditer(full):
            if m.group(2) in alias:
                alias.setdefault(m.group(1), alias[m.group(2)])
    by_path = re.compile(_ENV_PREFIX + _RUNNER + r"\s+\"?[^\s\"]*/(" + names + r")\"?" + _ARG)
    by_alias = (re.compile(_ENV_PREFIX + _RUNNER + r"\s+\"?\$\{?(" + "|".join(map(re.escape, alias)) + r")\}?\"?" + _ARG)
                if alias else None)
    for k, line in enumerate(full.split("\n"), 1):
        for pat, is_alias in ((by_path, False), (by_alias, True)):
            if pat is None:
                continue
            for m in pat.finditer(line):
                script = alias[m.group(2)] if is_alias else m.group(2)
                mode = (m.group(3) or "").strip("\"'") if m.group(3) and not m.group(3).startswith(("$", '"$')) \
                    else (m.group(3) or "")
                if mode.startswith((">", "2>", "&")) or mode in ("||", "&&"):
                    mode = ""
                env = tuple(re.findall(r"(" + UPPER + r")=", m.group(1)))
                out.setdefault(scripts[script], []).append(ShellCall(rel, k, mode, env))
    return out


def self_calls(views: Views) -> set[str]:
    """Режимы, которыми скрипт зовёт сам себя (`exec "$0" install …`)."""
    pat = re.compile(r"(?:exec|sh|bash)\s+\"?\$(?:0|\{?SELF(?:_PATH)?\}?)\"?\s+(\"?[-a-z][a-z0-9-]*\"?)")
    return {m.strip('"') for m in pat.findall(views.full)}


# ── вызовы в службе хоста ────────────────────────────────────────────────────

@dataclass
class CoreUse:
    modes: set[str] = field(default_factory=set)
    unresolved: list[int] = field(default_factory=list)   # строки, где режим — переменная без перечня
    env: set[str] = field(default_factory=set)


def module_constants(path: Path) -> dict[str, str]:
    """Строковые константы верхнего уровня модуля: имя → значение."""
    return _consts(ast.parse(path.read_text(encoding="utf-8")))


def _consts(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in tree.body:
        target = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            target, value = node.target.id, node.value
        if target and isinstance(value, ast.Constant) and isinstance(value.value, str):
            out[target] = value.value
    return out


def _imported(tree: ast.Module) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                out[a.asname or a.name] = (node.module, a.name)
    return out


def _docstrings(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def script_names_in(path: Path, scripts: dict[str, str]) -> dict[str, str]:
    """Имена (константы модуля и импортированные) → ключ скрипта, чьё значение —
    имя файла скрипта или путь к нему."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    refs: dict[str, str] = {}
    for name, value in _consts(tree).items():
        base = value.rsplit("/", 1)[-1]
        if base in scripts:
            refs[name] = scripts[base]
    for name, (mod, orig) in _imported(tree).items():
        try:
            value = getattr(importlib.import_module(mod), orig)
        except (ImportError, AttributeError):
            continue
        if isinstance(value, str) and value.rsplit("/", 1)[-1] in scripts:
            refs[name] = scripts[value.rsplit("/", 1)[-1]]
    return refs


def mentions(path: Path, scripts: dict[str, str]) -> set[str]:
    """Скрипты, имя файла которых стоит в строке модуля (не в докстринге)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = _docstrings(tree)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            for base, key in scripts.items():
                if base in node.value:
                    found.add(key)
    return found


def _resolve_in(module: str, expr: ast.expr, func: ast.AST) -> set[str] | None:
    """Значения переменной режима по перечню в той же функции: `x in (…)`,
    `x not in ИМЯ` (константа модуля), аннотация параметра `Literal`."""
    if not isinstance(expr, ast.Name):
        return None
    var = expr.id
    mod = importlib.import_module(module)
    for node in ast.walk(func):
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == var
                and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn))):
            comp = node.comparators[0]
            if isinstance(comp, (ast.Tuple, ast.Set, ast.List)) and all(
                    isinstance(e, ast.Constant) and isinstance(e.value, str) for e in comp.elts):
                return {typing.cast(str, typing.cast(ast.Constant, e).value) for e in comp.elts}
            if isinstance(comp, ast.Name) and hasattr(mod, comp.id):
                got = getattr(mod, comp.id)
                if all(isinstance(v, str) for v in got):
                    return set(got)
    if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for a in func.args.args:
            if a.arg == var and isinstance(a.annotation, ast.Name) and hasattr(mod, a.annotation.id):
                args = typing.get_args(getattr(mod, a.annotation.id))
                if args and all(isinstance(v, str) for v in args):
                    return set(args)
    return None


def core_uses(path: Path, scripts: dict[str, str], styles: dict[str, str], default: str | None,
              foreign_env: set[str]) -> dict[str, CoreUse]:
    """Что модуль службы хоста передаёт каждому скрипту: режимы (строки в
    списках аргументов) и ключи окружения (ключи словарей и `env["X"] = …`).

    Привязка к скрипту: список, чей первый элемент ссылается на имя скрипта, —
    к нему; иначе — к скрипту, на который ссылается функция (или помощник скрипта,
    которого она зовёт); функция без ссылок — к скриптам функций, которые её зовут;
    никто — к `default` модуля. Списки, начатые строкой-программой (`["apt-get", …]`), —
    не вызов скрипта. Режим аргументом помощника (`shhelpers`) — у вызывающего: литерал
    на месте параметра, который помощник кладёт в список вызова, или перечень значений
    переменной там (аннотация `Literal`, проверка в функции); не узнать — `unresolved`.
    `styles`: ключ скрипта → `dash` (режимы `--x` в любом месте списка), `word`
    (режим — второй элемент после пути), `none` (режимов нет: аргумент — данные).
    """
    rel = str(path.relative_to(_pkg.ROOT))
    module = rel[:-3].replace("/", ".")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    refs = script_names_in(path, scripts)
    # функции модуля и методы классов; вложенные (`def work()` внутри метода) — частью своего метода
    funcs = [n for top in tree.body for n in ([top] if not isinstance(top, ast.ClassDef) else top.body)
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    helpers = H.scan(tree, refs, styles, _imported(tree), _pkg.ROOT, lambda p: script_names_in(p, scripts))

    def names_in(node: ast.AST) -> set[str]:
        return H.names_in(node, refs)

    # зовущая помощника скрипта ссылается на этот скрипт, как если бы назвала его сама
    own: dict[str, set[str]] = {f.name: names_in(f) | {p.script for _, p in helpers.sites[id(f)]} for f in funcs}
    calls: dict[str, set[str]] = {f.name: set() for f in funcs}     # кто зовёт f
    for f in funcs:
        for n in ast.walk(f):
            if isinstance(n, ast.Call):
                fn = n.func
                # свои: `self.f(…)` и `f(…)`; `",".join(…)` — чужой метод, не функция модуля
                callee = (fn.attr if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name)
                          and fn.value.id == "self" else fn.id if isinstance(fn, ast.Name) else None)
                if callee in calls and callee != f.name:
                    calls[callee].add(f.name)
    bound = {k: set(v) for k, v in own.items()}
    for _ in range(len(funcs)):
        for name in bound:
            if not own[name]:
                got: set[str] = set()
                for caller in calls[name]:
                    got |= bound[caller]
                bound[name] = got
    out: dict[str, CoreUse] = {}

    def use(script: str) -> CoreUse:
        return out.setdefault(script, CoreUse())

    for f in funcs:
        targets = bound[f.name] or ({default} if default else set())
        local_ref = H.local_refs(f, refs)
        passed = {p.name for p in helpers.params[id(f)]}
        for n in ast.walk(f):
            # окружение
            keys: list[str] = []
            if isinstance(n, ast.Dict):
                keys = [k.value for k in n.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and isinstance(t.slice.value, str):
                        keys.append(t.slice.value)
            elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "setdefault"
                  and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)):
                keys.append(n.args[0].value)
            keys = [k for k in keys if re.fullmatch(UPPER, k) and k not in foreign_env]
            if keys:
                if len(targets) != 1:
                    raise AssertionError(f"{rel}:{getattr(n, 'lineno', 0)}: окружение {keys} — к какому скрипту, не понять ({targets})")
                use(next(iter(targets))).env |= set(keys)
            if not isinstance(n, ast.List) or not n.elts:
                continue
            first = n.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and not first.value.startswith("-"):
                continue                                    # другая программа
            head = names_in(first) or (local_ref.get(first.id, set()) if isinstance(first, ast.Name) else set())
            if head:
                if len(head) != 1:
                    raise AssertionError(f"{rel}:{n.lineno}: путь двух скриптов в одном списке")
                script = next(iter(head))
                rest = n.elts[1:]
            else:
                if not any(_dash_const(c) or _dash_fstr(c) for e in n.elts for c in ast.walk(e)):
                    continue                                # не список аргументов
                if len(targets) != 1:
                    raise AssertionError(f"{rel}:{n.lineno}: режимы {ast.unparse(n)} — к какому скрипту, не понять")
                script = next(iter(targets))
                rest = n.elts
            style = styles[script]
            u = use(script)
            if style == "none":
                if rest and isinstance(rest[0], ast.Constant):
                    u.modes.add(str(rest[0].value))       # строка там, где ждут данные, — тоже провал сверки
                elif not rest:
                    u.modes.add("")
                continue
            if style == "word":
                _word_mode(module, f, rest, u, n.lineno, passed)
            else:
                _dash_modes(rest, u, n.lineno, bool(head))
    for f in funcs:
        passed = {p.name for p in helpers.params[id(f)]}
        for call, p in helpers.sites[id(f)]:
            a = H.arg_of(call, p)
            if a is None or isinstance(a, ast.Name) and a.id in passed:
                continue                                    # умолчание или передан дальше: режим у зовущих эту функцию
            _helper_arg(module, f, a, p, styles[p.script], use(p.script), call.lineno, passed)
    return out


def _word_mode(module: str, f: H.Func, rest: list[ast.expr], u: CoreUse, line: int, passed: set[str]) -> None:
    """Режим скрипта `word` — первое слово хвоста; распакованный список, собранный в той же
    функции, — своими элементами; параметр помощника (`passed`) — у вызывающего."""
    if not rest:
        u.modes.add("")
        return
    e = rest[0]
    if isinstance(e, ast.Starred) and isinstance(e.value, ast.Name) and e.value.id not in passed:
        listed = _local_list(f, e.value.id)
        if listed is not None:
            _word_mode(module, f, listed + rest[1:], u, line, passed)
            return
    if isinstance(e, ast.Constant) and isinstance(e.value, str):
        u.modes.add(e.value)
        return
    vals = _resolve_in(module, e, f)
    if vals is not None:
        u.modes |= vals
    elif _name_of(e) not in passed:
        u.unresolved.append(line)


def _name_of(e: ast.expr) -> str | None:
    v = e.value if isinstance(e, ast.Starred) else e
    return v.id if isinstance(v, ast.Name) else None


def _dash_modes(rest: list[ast.expr], u: CoreUse, line: int, head: bool) -> None:
    found = False
    for e in rest:
        for c in ast.walk(e):
            if _dash_const(c):
                u.modes.add(str(typing.cast(ast.Constant, c).value))
                found = True
            elif _dash_fstr(c):
                u.unresolved.append(line)
                found = True
    if not found and head and not rest:
        u.modes.add("")


def _helper_arg(module: str, f: H.Func, a: ast.expr, p: H.Param, style: str, u: CoreUse, line: int,
                passed: set[str]) -> None:
    """Аргумент вызывающего на месте параметра-режима помощника. У `dash` режим — только
    то, что похоже на режим (`--x`, `f"--x-{v}"`): строка на этом месте у скриптов с `--`
    бывает и данными; у `word` — любая строка."""
    if p.starred:
        listed = a.elts if isinstance(a, ast.List) else _local_list(f, a.id) if isinstance(a, ast.Name) else None
        if listed is None:
            u.unresolved.append(line)
        elif style == "word":
            _word_mode(module, f, listed, u, line, passed)
        elif style == "dash":
            _dash_modes(listed, u, line, True)
        return
    if style == "none":
        return
    if isinstance(a, ast.Constant) and isinstance(a.value, str):
        if style == "word" or _dash_const(a):
            u.modes.add(a.value)
        return
    if isinstance(a, ast.JoinedStr):
        if style == "dash" and not _dash_fstr(a):
            return
        got = _fstr_values(module, f, a)
    else:
        got = _arg_values(module, f, a)
    if got is None:
        u.unresolved.append(line)
    else:
        u.modes |= got


def _local_list(f: ast.AST, name: str) -> list[ast.expr] | None:
    """Элементы списка, который присвоен имени в функции один раз (`args = ["add", x]`)."""
    got = [n.value.elts for n in ast.walk(f) if isinstance(n, ast.Assign) and len(n.targets) == 1
           and isinstance(n.targets[0], ast.Name) and n.targets[0].id == name and isinstance(n.value, ast.List)]
    return got[0] if len(got) == 1 else None


def _arg_values(module: str, f: H.Func, e: ast.expr) -> set[str] | None:
    """Значения переменной на месте режима: `Literal` аннотации параметра — договор шага,
    он полнее проверки в теле (`step == "stage"` и `step in ("revert", "drop")` — два
    сравнения, `_resolve_in` увидит одно); нет аннотации — перечень проверки."""
    if isinstance(e, ast.Name):
        mod = importlib.import_module(module)
        for a in f.args.posonlyargs + f.args.args + f.args.kwonlyargs:
            if a.arg == e.id and isinstance(a.annotation, ast.Name) and hasattr(mod, a.annotation.id):
                args = typing.get_args(getattr(mod, a.annotation.id))
                if args and all(isinstance(v, str) for v in args):
                    return set(args)
    return _resolve_in(module, e, f)


def _fstr_values(module: str, f: H.Func, e: ast.JoinedStr) -> set[str] | None:
    """`f"--join-{step}"` с перечнем значений `step` — его режимы; иной вид — не узнать."""
    parts = e.values
    if not (2 <= len(parts) <= 3 and isinstance(parts[0], ast.Constant) and isinstance(parts[1], ast.FormattedValue)
            and parts[1].conversion == -1 and parts[1].format_spec is None
            and (len(parts) == 2 or isinstance(parts[2], ast.Constant))):
        return None
    vals = _arg_values(module, f, parts[1].value)
    if vals is None:
        return None
    tail = str(typing.cast(ast.Constant, parts[2]).value) if len(parts) == 3 else ""
    return {f"{str(parts[0].value)}{v}{tail}" for v in vals}


def helper_scripts(path: Path, scripts: dict[str, str], styles: dict[str, str]) -> set[str]:
    """Скрипты, которые модуль зовёт через помощника — свой метод, функцию модуля или метод
    класса, импортированного из модуля службы хоста (`self._script.ran("--take", …)`)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    got = H.scan(tree, script_names_in(path, scripts), styles, _imported(tree), _pkg.ROOT,
                 lambda p: script_names_in(p, scripts))
    return {p.script for sites in got.sites.values() for _, p in sites}


def _dash_fstr(e: ast.AST) -> bool:
    return (isinstance(e, ast.JoinedStr) and bool(e.values) and isinstance(e.values[0], ast.Constant)
            and str(e.values[0].value).startswith("--"))


def _dash_const(e: ast.AST) -> bool:
    return isinstance(e, ast.Constant) and isinstance(e.value, str) and re.fullmatch(r"--[a-z][a-z0-9-]*", e.value) is not None

