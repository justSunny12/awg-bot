"""Код по объявлению: значение — кодовое слово, когда его источник объявлен в дереве `Literal` кодовых слов.

Сторож данных отказа видит код литералом и константой, а код часто едет полем носителя (`e.why` у
исключения со своим `Literal`), ответом функции (`-> Literal[…]`) или выбором из таблицы
`Mapping[str, Literal[…]]`. Тип узнаётся по разбору, без исполнения: у имени — из `except Класс as
имя`, аннотации параметра или присваивания с аннотацией в его функции, иначе — из объявленного ответа
функции, чей вызов ему присвоен; у класса — аннотация поля в теле класса или `self.поле: T` в методе.
`Literal` читается прямо, за псевдонимом (своим, взятым импортом или модулем), внутри `Final[…]`,
`Annotated[…]`, `Optional[…]` и `… | None`; все члены — кодовые слова, пустая строка — «причины нет»
(не текст), хотя бы один член — слово. Выбор из таблицы — `таблица[k]` и `таблица.get(k, код)`; без
кода по умолчанию `get` отдаёт `None`, и это не код.

Узкое правило `PASSED_ON`: поле `why` у `HostRefusal` — код причины службы хоста, переданный дальше
как есть. Провод держит его строкой не длиннее 64, а не перечнем: незнакомое слово причины соседа
разбор не отвергает, и сузить поле до `Literal` значило бы отвергать новые причины службы хоста.
"""
from __future__ import annotations

import ast
import re
from typing import Any, Callable

from tests5.kit.arch import Flow, _relative, last_name

_WORD = re.compile(r"[a-z][a-z0-9_]*")
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_WRAPS = frozenset({"Final", "Annotated", "Optional", "ClassVar"})
_MAPS = frozenset({"Mapping", "MutableMapping", "dict", "Dict"})
PASSED_ON: frozenset[tuple[str, str]] = frozenset({("HostRefusal", "why")})


def codes(words: list[str] | None) -> bool:
    return bool(words) and all(w == "" or _WORD.fullmatch(w) for w in words or ()) and any(words or ())


def _module_alias(b: Any, rel: str, name: str) -> str | None:
    """Файл модуля, взятого в `rel` именем `name` (`from пакет import модуль`, `import a.b as модуль`)."""
    pkg = ".".join(rel.split("/")[:-1])
    for n in ast.walk(b.trees[rel]):
        if isinstance(n, ast.ImportFrom):
            head = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
            for a in n.names:
                if (a.asname or a.name) == name:
                    found = b._file(f"{head}.{a.name}" if head else a.name)
                    if found is not None:
                        return str(found)
        elif isinstance(n, ast.Import):
            for a in n.names:
                if (a.asname or a.name) == name:
                    found = b._file(a.name)
                    if found is not None:
                        return str(found)
    return None


def _top(b: Any, rel: str, name: str, kind: Any, depth: int = 0) -> tuple[str, Any] | None:
    """Объявление уровня модуля (класс, функция или присваивание) — своё или взятое импортом."""
    for st in b.trees[rel].body:
        if kind is ast.Assign:
            if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in st.targets):
                return rel, st
            if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.target.id == name:
                return rel, st
        elif isinstance(st, kind) and st.name == name:
            return rel, st
    if depth < 3 and name in b.imports(rel):
        other, real = b.imports(rel)[name]
        return _top(b, other, real, kind, depth + 1)
    return None


def _defined(b: Any, rel: str, node: ast.expr, kind: Any) -> tuple[str, Any] | None:
    """Объявление, названное именем или `модуль.имя`, и файл, где оно стоит."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        found = _module_alias(b, rel, node.value.id)
        return None if found is None else _top(b, found, node.attr, kind)
    if isinstance(node, ast.Name):
        return _top(b, rel, node.id, kind)
    return None


def _args(ann: ast.Subscript) -> list[ast.expr]:
    return list(ann.slice.elts) if isinstance(ann.slice, ast.Tuple) else [ann.slice]


def literal_words(b: Any, rel: str, ann: ast.expr | None, depth: int = 0) -> list[str] | None:
    """Члены `Literal` за аннотацией; не `Literal` строк — `None`, `None` в объединении — без членов."""
    if ann is None or depth > 5:
        return None
    if isinstance(ann, ast.Constant):
        if ann.value is None:
            return []
        if isinstance(ann.value, str):
            try:
                return literal_words(b, rel, ast.parse(ann.value, mode="eval").body, depth + 1)
            except SyntaxError:
                return None
        return None
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        parts = [literal_words(b, rel, ann.left, depth + 1), literal_words(b, rel, ann.right, depth + 1)]
        return None if None in parts else [w for p in parts for w in p or ()]
    if isinstance(ann, ast.Subscript):
        head = last_name(ann.value)
        if head == "Literal":
            got = _args(ann)
            ok = all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in got)
            return [str(a.value) for a in got if isinstance(a, ast.Constant)] if ok else None
        if head in _WRAPS:
            return literal_words(b, rel, _args(ann)[0], depth + 1)
        if head == "Union":
            parts = [literal_words(b, rel, a, depth + 1) for a in _args(ann)]
            return None if None in parts else [w for p in parts for w in p or ()]
        return None
    found = _defined(b, rel, ann, ast.Assign) if isinstance(ann, (ast.Name, ast.Attribute)) else None
    if found is None or found[1].value is None:
        return None
    return literal_words(b, found[0], found[1].value, depth + 1)


def _bare(ann: ast.expr) -> ast.expr:
    """`T | None`, `Optional[T]` — `T`."""
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        return _bare(ann.right if isinstance(ann.left, ast.Constant) else ann.left)
    if isinstance(ann, ast.Subscript) and last_name(ann.value) in _WRAPS:
        return _bare(_args(ann)[0])
    return ann


def _type_of(b: Any, rel: str, flow: Flow, name: ast.Name) -> tuple[str, ast.expr] | None:
    """Объявленный тип имени: (файл аннотации, аннотация)."""
    cur = flow._up.get(id(name))
    while cur is not None and not isinstance(cur, _FUNCS):     # `except Класс as имя`, в котором стоит узел
        if isinstance(cur, ast.ExceptHandler) and cur.name == name.id and cur.type is not None:
            return rel, cur.type
        cur = flow._up.get(id(cur))
    scope = flow.scope(name)
    for n in flow.own(scope):
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == name.id:
            return rel, n.annotation
    args = getattr(scope, "args", None)
    if args is not None:
        for a in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            if a.arg == name.id and a.annotation is not None:
                return rel, a.annotation
    for src in flow.sources(name):
        if isinstance(src, ast.Call):
            fn = _defined(b, rel, src.func, _FUNCS)
            if fn is not None and fn[1].returns is not None:
                return fn[0], fn[1].returns
    return None


def _field(cls: ast.ClassDef, attr: str) -> ast.expr | None:
    for st in cls.body:
        if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.target.id == attr:
            return st.annotation
    for fn in cls.body:
        if isinstance(fn, _FUNCS):
            for n in ast.walk(fn):
                if (isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Attribute) and n.target.attr == attr
                        and last_name(n.target.value) == "self"):
                    return n.annotation
    return None


def _table(b: Any, rel: str, node: ast.expr) -> list[str] | None:
    """Члены `Literal` значений таблицы уровня модуля `Mapping[K, Literal[…]]`."""
    found = _defined(b, rel, node, ast.Assign) if isinstance(node, (ast.Name, ast.Attribute)) else None
    if found is None or not isinstance(found[1], ast.AnnAssign):
        return None
    ann = _bare(found[1].annotation)
    if not (isinstance(ann, ast.Subscript) and last_name(ann.value) in _MAPS):
        return None
    return literal_words(b, found[0], _args(ann)[-1])


def typed_code(b: Any, rel: str, flow: Flow, value: ast.expr, is_code: Callable[[ast.expr], bool]) -> bool:
    """Поле носителя, ответ функции, выбор из таблицы или имя, объявленные `Literal` кодовых слов."""
    if isinstance(value, ast.Name):
        typed = _type_of(b, rel, flow, value)
        return typed is not None and codes(literal_words(b, typed[0], typed[1]))
    if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
        typed = _type_of(b, rel, flow, value.value)
        if typed is None:
            return False
        cls = _bare(typed[1])
        if (last_name(cls), value.attr) in PASSED_ON:
            return True
        found = _defined(b, typed[0], cls, ast.ClassDef)
        return found is not None and codes(literal_words(b, found[0], _field(found[1], value.attr)))
    if isinstance(value, ast.Call):
        func = value.func
        if isinstance(func, ast.Attribute) and func.attr == "get":
            table = _table(b, rel, func.value)
            if table is not None:
                return codes(table) and len(value.args) == 2 and is_code(value.args[1])
        fn = _defined(b, rel, func, _FUNCS)
        return fn is not None and codes(literal_words(b, fn[0], fn[1].returns))
    if isinstance(value, ast.Subscript) and not isinstance(value.slice, ast.Slice):
        return codes(_table(b, rel, value.value))
    return False
