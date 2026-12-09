"""Перечни причин отказов против кода и договоров: слова провода и ядра агента (`proto/errors.WIRE_WHY`) —
против мест подъёма и читателей; коды службы хоста (`core/model.py`) — против докстрок операций и мест
подъёма (сторожа — `tests5/arch/test_why_lists.py`, правила — там).

Разбор только статический: причина — строковый литерал или строковая константа модуля; иное (параметр,
выражение) здесь не судится — форму причины держит сторож `reasons`.
"""
from __future__ import annotations

import ast
import re
from typing import Iterable, Mapping

ERROR_CTORS = frozenset({"ApiError", "RemoteError"})
BUILDERS = {"invalid": 1}                    # конструктор отказа `invalid(путь, слово)`: позиция слова
# форма называния кода в докстроке договора: `вид{…why: a | b…}`
FORM = re.compile(r"`([a-z_]+)\{([^`{}]*)\}`")
WHY_WORDS = re.compile(r"\bwhy:\s*([a-z][a-z0-9_]*(?:\s*\|\s*[a-z][a-z0-9_]*)*)")

Pair = tuple[str | None, str, int]           # (вид отказа или None — вид не литерал, слово, строка)


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _str_consts(tree: ast.Module) -> dict[str, str]:
    """Строковые константы модуля верхнего уровня."""
    out: dict[str, str] = {}
    for st in tree.body:
        targets = st.targets if isinstance(st, ast.Assign) else [st.target] if isinstance(st, ast.AnnAssign) else []
        value = getattr(st, "value", None)
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            out.update({t.id: value.value for t in targets if isinstance(t, ast.Name)})
    return out


def _word(node: ast.expr | None, consts: Mapping[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    return None


def _why_of(node: ast.expr) -> ast.expr | None:
    """Значение ключа `why` словаря-литерала или `dict(why=…)`; `None` — не словарь или ключа нет."""
    if isinstance(node, ast.Dict):
        return next((v for k, v in zip(node.keys, node.values)
                     if isinstance(k, ast.Constant) and k.value == "why"), None)
    if isinstance(node, ast.Call) and _call_name(node) == "dict":
        return next((k.value for k in node.keywords if k.arg == "why"), None)
    return None


def raised(src: str) -> list[Pair]:
    """Каждая причина-слово в данных отказа: `ApiError`/`RemoteError(вид, {…why…})`, пара `(вид, {…why…})`
    (исход `Outcome(error=…)`, запись исхода), `invalid(путь, слово)` — вид `invalid`; вид не литералом и
    словарь с `why` вне этих мест в теле функции — вид `None` (слово обязано быть в перечне хоть какого вида).
    Словари верхнего уровня модуля — таблицы (образцы полей каталога событий), не данные отказа."""
    tree = ast.parse(src)
    consts = _str_consts(tree)
    out: list[Pair] = []
    owned: set[int] = set()
    tables = {id(n) for st in tree.body if isinstance(st, (ast.Assign, ast.AnnAssign)) and st.value is not None
              for n in ast.walk(st.value) if isinstance(n, ast.Dict)}
    for node in ast.walk(tree):
        kind: ast.expr | None = None
        data: ast.expr | None = None
        if isinstance(node, ast.Call) and _call_name(node) in ERROR_CTORS and node.args:
            kind = node.args[0]
            data = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "data"),
                                                                None)
        elif isinstance(node, (ast.Tuple, ast.List)) and len(node.elts) == 2 \
                and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str):
            kind, data = node.elts
        elif isinstance(node, ast.Call) and _call_name(node) in BUILDERS:
            at = BUILDERS[_call_name(node)]
            arg = node.args[at] if len(node.args) > at else next((k.value for k in node.keywords if k.arg == "why"),
                                                                 None)
            word = _word(arg, consts)
            if word is not None:
                out.append(("invalid", word, node.lineno))
            continue
        if data is None or id(data) in owned:
            continue
        why = _why_of(data)
        if why is None:
            continue
        owned.add(id(data))
        word = _word(why, consts)
        if word is not None:
            name = kind.value if isinstance(kind, ast.Constant) and isinstance(kind.value, str) else None
            out.append((name, word, data.lineno))
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict) and id(node) not in owned and id(node) not in tables:
            word = _word(_why_of(node), consts)
            if word is not None:
                out.append((None, word, node.lineno))
    return out


def _is_why(node: ast.expr) -> bool:
    """Выражение — причина отказа: `….get("why")`, `…["why"]`, `….why`, имя `why`, любое из них в `str(…)`."""
    if isinstance(node, ast.Call) and _call_name(node) == "str" and node.args:
        return _is_why(node.args[0])
    if isinstance(node, ast.Call) and _call_name(node) == "get" and node.args:
        return isinstance(node.args[0], ast.Constant) and node.args[0].value == "why"
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Constant) and node.slice.value == "why"
    if isinstance(node, ast.Attribute):
        return node.attr == "why"
    return isinstance(node, ast.Name) and node.id == "why"


def _set_consts(tree: ast.Module) -> dict[str, frozenset[str]]:
    """Множества слов модуля верхнего уровня: `frozenset({…})`, `{…}`."""
    out: dict[str, frozenset[str]] = {}
    for st in tree.body:
        targets = st.targets if isinstance(st, ast.Assign) else [st.target] if isinstance(st, ast.AnnAssign) else []
        value = getattr(st, "value", None)
        if isinstance(value, ast.Call) and _call_name(value) in ("frozenset", "set") and value.args:
            value = value.args[0]
        if isinstance(value, (ast.Set, ast.List, ast.Tuple)):
            words = frozenset(e.value for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
            out.update({t.id: words for t in targets if isinstance(t, ast.Name)})
    return out


def compared(src: str) -> set[str]:
    """Слова, с которыми читатель сравнивает причину отказа (`==`, `!=`, `in`, `not in` литералом, множеством
    литералов или множеством-константой модуля): по ним он решает (повтор, «исход не узнан»)."""
    tree = ast.parse(src)
    sets = _set_consts(tree)
    out: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        if not any(_is_why(s) for s in sides):
            continue
        for s in sides:
            if isinstance(s, ast.Constant) and isinstance(s.value, str):
                out.add(s.value)
            elif isinstance(s, (ast.Set, ast.List, ast.Tuple)):
                out.update(e.value for e in s.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
            elif isinstance(s, ast.Name) and s.id in sets:
                out.update(sets[s.id])
    return out


def wire_gaps(found: Iterable[tuple[str | None, str, str]], table: Mapping[str, frozenset[str]]) -> list[str]:
    """Расхождения мест подъёма (вид, слово, место) с таблицей — в обе стороны: слово вне таблицы своего вида
    (вид `None` — вне всех), слово таблицы, которого никто не поднимает."""
    found = list(found)
    union = frozenset().union(*table.values())
    out = [f"{place}: {kind or '?'}{{why: {word}}} — слова нет в WIRE_WHY"
           for kind, word, place in found if word not in (union if kind is None else table.get(kind, ()))]
    seen = {(k, w) for k, w, _ in found}
    loose = {w for k, w, _ in found if k is None}
    out += [f"WIRE_WHY[{kind!r}]: {word} — никто не поднимает" for kind, words in sorted(table.items())
            for word in sorted(words) if (kind, word) not in seen and word not in loose]
    return out


def named(src: str) -> list[tuple[str, str, str]]:
    """(вид, слово, метод) каждого кода, названного в докстроке метода класса договора формой
    `` `вид{…why: a | b…}` ``."""
    out: list[tuple[str, str, str]] = []
    for cls in ast.parse(src).body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for m in FORM.finditer(ast.get_docstring(fn) or ""):
                w = WHY_WORDS.search(m.group(2))
                if w is not None:
                    out += [(m.group(1), word.strip(), f"{cls.name}.{fn.name}") for word in w.group(1).split("|")]
    return out


# функции службы хоста, которые кладут в `why` переданное слово: имя → (вид отказа или None — вид задаёт
# вызывающий, позиция слова, слово при пропущенном аргументе)
FORWARDS: dict[str, tuple[str | None, int, str | None]] = {
    "exit_failed": ("failed", 2, "exit"),       # шаг, на котором программа отказала; без шага — `exit`
    "_systemctl": ("failed", 0, None),          # глагол `systemctl` — шаг отказа (`core/unit/adapter.py`)
    "_nft": ("failed", 2, None),                # шаг `nft` (`core/fw/acct.py`)
    "_denied": ("denied", 0, None),             # отказ подписи выпуска (`core/update/ops.py`)
    "_restore_denied": (None, 0, None),         # отказ запуска восстановления, вид — вторым аргументом
}


def host_raised(src: str) -> set[tuple[str | None, str]]:
    """(вид или None, слово) каждой причины, которую поднимает модуль службы хоста: места подъёма `raised`
    и слова, переданные литералом или константой модуля функциям `FORWARDS`. Слово в argv программы, ключ
    словаря, имя шага исполнения подъёмом не считаются."""
    tree = ast.parse(src)
    consts = _str_consts(tree)
    out: set[tuple[str | None, str]] = {(k, w) for k, w, _ in raised(src)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _call_name(node) not in FORWARDS:
            continue
        kind, at, default = FORWARDS[_call_name(node)]
        word = _word(node.args[at], consts) if len(node.args) > at else default
        if word is not None:
            out.add((kind, word))
    return out


def host_gaps(lists: Mapping[str, frozenset[str]], wire: Mapping[str, frozenset[str]],
              said: Iterable[tuple[str, str, str]], up: set[tuple[str | None, str]]) -> list[str]:
    """Расхождения перечней службы хоста (вид → слова) с договорами и кодом: слово перечня не названо ни одной
    операцией формой `вид{why: слово}` или его не поднимает ни одно место подъёма своего вида (`up` —
    `host_raised` по коду службы хоста; вид None — подходит любой); названное слово — не из перечня своего
    вида и не слово провода того же вида."""
    said = list(said)
    have = {(k, w) for k, w, _ in said}
    out = [f"{kind}: {word} — ни одна операция договора не называет `{kind}{{why: {word}}}`"
           for kind, words in sorted(lists.items()) for word in sorted(words) if (kind, word) not in have]
    out += [f"{kind}: {word} — в коде службы хоста не поднимается"
            for kind, words in sorted(lists.items()) for word in sorted(words)
            if (kind, word) not in up and (None, word) not in up]
    out += [f"{op}: `{kind}{{why: {word}}}` — слова нет ни в перечне вида, ни в словах провода"
            for kind, word, op in said if word not in lists.get(kind, frozenset()) | wire.get(kind, frozenset())]
    return out


def doc_named(doc: str) -> set[tuple[str, str]]:
    """(вид, слово) каждого кода, названного в тексте формой `` `вид{…why: a | b…}` ``."""
    return {(m.group(1), word.strip()) for m in FORM.finditer(doc or "")
            for w in [WHY_WORDS.search(m.group(2))] if w is not None for word in w.group(1).split("|")}


__all__ = ["FORM", "FORWARDS", "WHY_WORDS", "raised", "compared", "wire_gaps", "named", "host_raised", "host_gaps",
           "doc_named"]
