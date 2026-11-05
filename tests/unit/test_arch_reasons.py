"""Сторож причин отказов провода: причина — кодовое слово, а не фраза.

В `awgbot/proto/**/*.py` проверяются данные отказа — словарь с ключом `"why"`
(литералом `{…}` или `dict(why=…)`), словарь, переданный вторым аргументом
(или `data=`) в `ApiError`/`RemoteError`, запись `данные["ключ"] = …` в такой
словарь — и вызов `invalid(path, why, want)`:

- `why` — строковый литерал вида `[a-z][a-z0-9_]*` или константа модуля с
  таким значением; имя переменной — только параметр самого `invalid` (его
  вызовы проверяются здесь же); всё прочее (локальная переменная, атрибут,
  f-строка, склейка) — провал: статически не проверить — значит нельзя;
- `want` — имя типа или кодовое слово: литерал-идентификатор, имя, атрибут
  (`cls.__name__`); фраза, f-строка, склейка — провал;
- `os` — единственное место свободного текста (текст ошибки системы) и только
  обрезанный: `str(имя)[:N]` или `clip(…)`;
- `path` — путь до места: литералы без пробелов, имена и атрибуты, склейка и
  f-строка из них, срез самого пути; значение с провода — только `clip(…)`;
- любой другой ключ — белый список: литерал-кодовое слово (или пустая
  строка), число, булево, `None`, константа модуля (или константа proto,
  импортированная по имени или модулем) с таким значением, `clip(…)`,
  `len(…)`, целые выражения из них и короткий перечень `KNOWN_VALUES` — свои
  значения процесса, не с провода, каждое с пояснением; всё прочее —
  сырое значение с провода, атрибут исключения, `str`, `.decode()`, срез —
  провал;
- данные отказа собираются явно: в словарь не вливаются чужие данные
  (`**…`, кроме `invalid(…).data`), `dict(…)` — только с ключами-словами,
  `update` и `|=` — только литералом; аргумент данных `ApiError`/`RemoteError`
  и второй элемент `Outcome(error=…)` — словарь, собранный явно, или имя
  такого словаря;
- `invalid(*…)` разворачивается, если это литерал кортежа или списка, иначе
  провал; `invalid(**…)` — провал.

Цена ошибки: причина уходит по проводу в другую часть и в журнал; фраза в ней
— это текст для человека, который провод выдаёт вместо клиента: язык и
формулировку не поменять без новой версии провода, клиент не может разобрать
причину и выбрать реакцию, а сторож терминов и вычитка таких строк не видят;
текст исключения под чужим ключом уносит наружу пути и подробности хоста.
Текст для человека рисует клиент по кодовому слову.
"""
from __future__ import annotations

import ast
import functools
import re
import textwrap
from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT, module_name

pytestmark = pytest.mark.unit

WORD = re.compile(r"[a-z][a-z0-9_]*")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
RULE = "причина отказа — кодовое слово [a-z][a-z0-9_]*, текст для человека рисует клиент"
# конструкторы данных отказа: имя функции → (позиция why, позиция want)
BUILDERS = {"invalid": (1, 2)}
ERRORS = frozenset({"ApiError", "RemoteError"})
# перевыпуск отказа — только методами в errors.py: (класс, метод) → параметр-отказ,
# чьи данные метод берёт целиком (кроме собственных self.data любого метода класса)
ERRORS_MODULE = "awgbot.proto.errors"
OWN_DATA: dict[tuple[str, str], str] = {("RemoteError", "of"): "error"}
# Отказ соседа с провода: `ApiError.from_wire` — единственная точка, где он входит
# (код, сообщение и данные ответа); своему клиенту он дальше не пересылается —
# диспетчер заменяет его на `unavailable{via, code}`. Законно ровно то, что есть:
# `cls(name, payload)` с `payload` из `data` ответа и добавленными `code`/`message`
# для незнакомого кода. Значения присваиваний сверяются дословно: любое
# изменение тела снова судится.
FROM_WIRE: dict[tuple[str, str], tuple[str, frozenset[str]]] = {
    ("ApiError", "from_wire"): ("payload", frozenset({
        "dict(data) if isinstance(data, dict) else {}",
        "{'code': code, 'message': message, **payload}",
    })),
}


def _error_ctor(node: ast.Call, in_error_class: bool) -> bool:
    """Конструктор отказа: `ApiError(…)`/`RemoteError(…)`, а внутри классов
    отказа — и `cls(…)`, `type(self)(…)`."""
    if _call_name(node) in ERRORS and not (isinstance(node.func, ast.Name) and node.func.id == "type"):
        return True
    if not in_error_class:
        return False
    f = node.func
    return ((isinstance(f, ast.Name) and f.id == "cls")
            or (isinstance(f, ast.Call) and isinstance(f.func, ast.Name) and f.func.id == "type"
                and len(f.args) == 1 and isinstance(f.args[0], ast.Name) and f.args[0].id == "self"))
FREE_TEXT = frozenset({"str", "repr", "format", "join", "format_exc", "format_exception", "strerror"})
TRIMMERS = frozenset({"clip"})
INT_OPS = (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod)
# Значения данных отказа из нынешнего proto, которые не с провода и не текст: свои
# имена и числа процесса. Перечень короткий и пополняется только с пояснением.
KNOWN_VALUES: dict[str, str] = {
    "e.name": "имя кода отказа соседа — кодовое слово, разобранное кадром",
    "rid": "идентификатор запроса, собранный исполнителем",
    "limit": "свой потолок времени вызова, мс",
    "lo": "нижний предел из аннотации типа",
    "hi": "верхний предел из аннотации типа",
    "self._v": "своя версия процесса",
}


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _phrase(text: str) -> bool:
    """Текст для человека: пробел или буква не латиницей."""
    return any(ch.isspace() or (ch.isalpha() and not ch.isascii()) for ch in text)


def _module_constants(tree: ast.Module) -> dict[str, list[object]]:
    out: dict[str, list[object]] = {}
    for st in tree.body:
        targets = st.targets if isinstance(st, ast.Assign) else [st.target] if isinstance(st, ast.AnnAssign) else []
        value = getattr(st, "value", None)
        for t in targets:
            if isinstance(t, ast.Name):
                out.setdefault(t.id, []).append(value.value if isinstance(value, ast.Constant) else value)
    return out


def _free_text(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Call) and _call_name(n) in FREE_TEXT for n in ast.walk(node))


def _trimmed(node: ast.expr) -> bool:
    return ((isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice) and node.slice.upper is not None)
            or (isinstance(node, ast.Call) and _call_name(node) in TRIMMERS))


def _int_expr(node: object) -> bool:
    """Целое, собранное из целых литералов (`1 << 20`, `64 * 1024`)."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, int) and not isinstance(node.value, bool)
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, ast.USub) and _int_expr(node.operand)
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, (*INT_OPS, ast.LShift, ast.RShift)) and _int_expr(node.left) and _int_expr(node.right)
    return False


def _plain_const(value: object) -> bool:
    """Значение константы модуля, годное в данные отказа: кодовое слово, число, булево."""
    if isinstance(value, ast.AST):
        return _int_expr(value)
    return value is None or isinstance(value, (bool, int)) or (isinstance(value, str) and bool(WORD.fullmatch(value)))


def _module_file(mod: str) -> Path | None:
    base = ROOT.joinpath(*mod.split("."))
    for f in (base.with_suffix(".py"), base / "__init__.py"):
        if f.is_file():
            return f
    return None


@functools.lru_cache(maxsize=None)
def _consts_of(mod: str) -> dict[str, list[object]]:
    """Константы модуля дерева, импортированные по имени: проверяются по месту определения."""
    f = _module_file(mod)
    return _module_constants(ast.parse(f.read_text(encoding="utf-8"))) if f is not None else {}


def _os_text(node: ast.expr) -> bool:
    """Текст ошибки системы: `str(имя)[:N]` или `clip(…)`."""
    if isinstance(node, ast.Call) and _call_name(node) in TRIMMERS:
        return True
    return (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice) and node.slice.upper is not None
            and node.slice.lower is None and isinstance(node.value, ast.Call) and _call_name(node.value) == "str"
            and len(node.value.args) == 1 and isinstance(node.value.args[0], ast.Name))


def _untrimmed_free_text(node: ast.AST) -> bool:
    """Свободный текст, не обрезанный срезом: в пути до места имя поля с
    провода приводится `str(…)` и сразу режется (`str(key)[:64]`)."""
    if isinstance(node, ast.Subscript) and _trimmed(node):
        return False
    if isinstance(node, ast.Call) and _call_name(node) in FREE_TEXT:
        return True
    return any(_untrimmed_free_text(c) for c in ast.iter_child_nodes(node))


class _Scan(ast.NodeVisitor):
    def __init__(self, tree: ast.Module, module: str | None = None) -> None:
        self.module = module
        self.classes: list[str] = []
        self.consts = _module_constants(tree)
        self.mods: dict[str, str] = {}                     # имя → модуль awgbot.proto, связанный импортом
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").startswith("awgbot.proto"):
                for a in node.names:
                    sub = f"{node.module}.{a.name}"
                    if _module_file(sub) is not None:
                        self.mods[a.asname or a.name] = sub
                    elif a.name in _consts_of(node.module or ""):
                        self.consts.setdefault(a.asname or a.name, _consts_of(node.module or "")[a.name])
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname and a.name.startswith("awgbot.proto"):
                        self.mods[a.asname] = a.name
        self.out: list[str] = []
        self.funcs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        self.data_names: list[set[str]] = [_data_names(tree)]   # имена словарей отказа по областям

    def bad(self, node: ast.AST, what: str) -> None:
        self.out.append(f"{getattr(node, 'lineno', 0)}: {what}")

    # ── значения ────────────────────────────────────────────────────────────

    def _param_of_builder(self, name: str) -> bool:
        if not self.funcs:
            return False
        f = self.funcs[-1]
        args = [a.arg for a in (*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs)]
        return f.name in BUILDERS and name in args

    def why(self, v: ast.expr) -> None:
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            if not WORD.fullmatch(v.value):
                self.bad(v, repr(v.value))
            return
        if isinstance(v, ast.Name):
            if self._param_of_builder(v.id):
                return
            if v.id in self.consts:
                for value in self.consts[v.id]:
                    if not (isinstance(value, str) and WORD.fullmatch(value)):
                        self.bad(v, f"{v.id} = {value!r}" if not isinstance(value, ast.AST) else
                                 f"{v.id} = {ast.unparse(value)}")
                return
            self.bad(v, f"{v.id} — не литерал и не константа модуля")
            return
        self.bad(v, ast.unparse(v))

    def want(self, v: ast.expr) -> None:
        if isinstance(v, ast.Constant):
            if v.value is not None and not (isinstance(v.value, str) and IDENT.fullmatch(v.value)):
                self.bad(v, f"want {v.value!r}")
            return
        if isinstance(v, ast.Name):
            for value in self.consts.get(v.id, []):
                if not (isinstance(value, str) and IDENT.fullmatch(value)):
                    self.bad(v, f"want {v.id} = {value!r}")
            return
        if isinstance(v, ast.Attribute) and not _free_text(v):
            return
        self.bad(v, f"want {ast.unparse(v)}")

    def other(self, key: str, v: ast.expr) -> None:
        if key == "why":
            return self.why(v)
        if key == "want":
            return self.want(v)
        if key == "os":
            if not (_os_text(v) or self._plain(v) is None):
                self.bad(v, f"os {ast.unparse(v)} — текст ошибки системы только как str(имя)[:N] или clip(…)")
            return
        if key == "path":
            return self.path(v)
        why = self._plain(v)
        if why is not None:
            self.bad(v, f"{key} {ast.unparse(v)} — {why}")

    def path(self, v: ast.expr) -> None:
        """Путь до места: собирается из имён полей и самого пути; значение с
        провода в нём — только через `clip`."""
        if isinstance(v, ast.IfExp):
            self.path(v.body)
            self.path(v.orelse)
        elif isinstance(v, ast.BinOp) and isinstance(v.op, ast.Add):
            self.path(v.left)
            self.path(v.right)
        elif isinstance(v, ast.JoinedStr):
            for part in v.values:
                self.path(part.value if isinstance(part, ast.FormattedValue) else part)
        elif isinstance(v, ast.Constant):
            if not isinstance(v.value, str) or _phrase(v.value):
                self.bad(v, f"path {v.value!r}")
        elif isinstance(v, ast.Subscript) and isinstance(v.slice, ast.Slice):
            if not isinstance(v.value, (ast.Name, ast.Attribute)):
                self.bad(v, f"path {ast.unparse(v)} — срез только у самого пути, значение с провода — clip(…)")
        elif isinstance(v, ast.Call):
            if _call_name(v) not in TRIMMERS:
                self.bad(v, f"path {ast.unparse(v)} — значение с провода в пути только через clip(…)")
        elif not isinstance(v, (ast.Name, ast.Attribute)):
            self.bad(v, f"path {ast.unparse(v)}")

    def _plain(self, v: ast.expr) -> str | None:
        """Белый список значений данных отказа (кроме why, want, path, os);
        `None` — значение годно, иначе — почему нет."""
        if isinstance(v, ast.Constant):
            if isinstance(v.value, str):
                return None if v.value == "" or WORD.fullmatch(v.value) else "строка — только кодовое слово"
            return None if v.value is None or isinstance(v.value, (bool, int)) else "только число, булево, None"
        if isinstance(v, ast.Name):
            if v.id in self.consts:
                ok = all(_plain_const(x) for x in self.consts[v.id])
                return None if ok else "константа модуля — не кодовое слово и не число"
            return None if v.id in KNOWN_VALUES else "имя не из белого списка — значение с провода оберни в clip(…)"
        if isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) and v.value.id in self.mods:
            values = _consts_of(self.mods[v.value.id]).get(v.attr)
            if values is not None:
                return None if all(_plain_const(x) for x in values) else "константа — не кодовое слово и не число"
        if isinstance(v, ast.Attribute):
            return None if ast.unparse(v) in KNOWN_VALUES else (
                "атрибут не из белого списка — значение с провода оберни в clip(…)")
        if isinstance(v, ast.Call):
            return None if _call_name(v) in TRIMMERS | {"len"} else (
                "вызов — только clip(…) и len(…); свободный текст — только под ключом os")
        if isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.USub):
            return self._int(v.operand)
        if isinstance(v, ast.BinOp) and isinstance(v.op, INT_OPS):
            return self._int(v.left) or self._int(v.right)
        return "не литерал, не константа, не clip(…) и не целое выражение"

    def _int(self, v: ast.expr) -> str | None:
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            return "строка в выражении — только кодовое слово отдельно"
        if isinstance(v, (ast.Call,)) and _call_name(v) != "len":
            return "в целом выражении — только числа, len(…) и константы"
        return self._plain(v)

    # ── словари отказа ─────────────────────────────────────────────────────

    @staticmethod
    def _pairs(node: ast.expr) -> list[tuple[str, ast.expr]] | None:
        """(ключ, значение) словаря-литерала или `dict(…)`; `None` — не словарь."""
        if isinstance(node, ast.Dict):
            return [(k.value, v) for k, v in zip(node.keys, node.values)
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
            return [(k.arg, k.value) for k in node.keywords if k.arg is not None]
        return None

    def data(self, node: ast.expr, force: bool = False) -> bool:
        """Проверить словарь данных отказа. `force` — место, где данные отказа
        заведомо (аргумент `ApiError`, словарь отказа по имени): там годен только
        словарь, собранный явно, имя такого словаря или `.data` отказа `invalid(…)`."""
        pairs = self._pairs(node)
        if pairs is None:
            if force and not self._data_ref(node):
                self.bad(node, f"{ast.unparse(node)} — данные отказа только словарём, собранным явно")
            return force
        if not (force or any(k == "why" for k, _ in pairs)):
            return False
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if k is None and not (self._builder_data(v) or self._own_data(v, spread=True)):
                    self.bad(v, f"**{ast.unparse(v)} — чужие данные отказа не вливаются: ключи только явно")
                elif k is not None and not (isinstance(k, ast.Constant) and isinstance(k.value, str)):
                    self.bad(k, f"ключ {ast.unparse(k)} — ключи данных отказа только литералом")
        else:
            assert isinstance(node, ast.Call)
            if node.args or any(k.arg is None for k in node.keywords):
                self.bad(node, f"{ast.unparse(node)} — данные отказа только явными ключами")
        for k, v in pairs:
            self.other(k, v)
        return True

    @staticmethod
    def _builder_data(v: ast.expr) -> bool:
        """`invalid(…).data` — данные отказа, собранные проверяемым конструктором."""
        return (isinstance(v, ast.Attribute) and v.attr == "data" and isinstance(v.value, ast.Call)
                and _call_name(v.value) in BUILDERS)

    def _data_ref(self, v: ast.expr) -> bool:
        if self._from_wire(v) and isinstance(v, ast.Name):
            return True
        return ((isinstance(v, ast.Name) and v.id in self.data_names[-1]) or self._builder_data(v)
                or (isinstance(v, ast.Constant) and v.value is None) or self._own_data(v))

    def _own_data(self, v: ast.expr, spread: bool = False) -> bool:
        """Перевыпуск отказа его же методами (`OWN_DATA`): внутри метода класса
        отказа в `awgbot/proto/errors.py` — собственные `self.data` (целиком или
        влитые с литеральными ключами) и `error.data` параметра-отказа в
        `RemoteError.of`. Больше нигде: в другом модуле `X.data` — нарушение."""
        if self.module != ERRORS_MODULE or not self.classes or not self.funcs:
            return False
        cls, fn = self.classes[-1], self.funcs[-1]
        if cls not in ERRORS or not (isinstance(v, ast.Attribute) and v.attr == "data"
                                     and isinstance(v.value, ast.Name)):
            return False
        params = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)]
        if params and v.value.id == params[0] == "self" and not any(
                isinstance(d, ast.Name) and d.id in ("classmethod", "staticmethod") for d in fn.decorator_list):
            return True
        return not spread and (cls, fn.name) in OWN_DATA and v.value.id == OWN_DATA[(cls, fn.name)] \
            and v.value.id in params

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()

    # ── обход ──────────────────────────────────────────────────────────────

    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, (ast.Dict, ast.Call)) and not getattr(node, "_seen", False):
            self.data(node)                                # словарь с why — данные отказа
        super().generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.funcs.append(node)
        self.data_names.append(_data_names(node, bool(self.classes) and self.classes[-1] in ERRORS))
        self.generic_visit(node)
        self.data_names.pop()
        self.funcs.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def _from_wire(self, v: ast.expr | None = None) -> bool:
        """Внутри `ApiError.from_wire` в errors.py: имя `payload` и его два
        присваивания — дословно как в перечне `FROM_WIRE`."""
        if self.module != ERRORS_MODULE or not self.classes or not self.funcs:
            return False
        entry = FROM_WIRE.get((self.classes[-1], self.funcs[-1].name))
        if entry is None:
            return False
        name, forms = entry
        if v is None:
            return True
        return (isinstance(v, ast.Name) and v.id == name) or ast.unparse(v) in forms

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node)
        if _error_ctor(node, bool(self.classes) and self.classes[-1] in ERRORS):
            arg = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "data"),
                                                               None)
            if arg is not None and self.data(arg, force=True):
                arg._seen = True                           # type: ignore[attr-defined]
        if name == "Outcome":
            err = next((k.value for k in node.keywords if k.arg == "error"), None)
            if isinstance(err, ast.Tuple) and len(err.elts) == 2 and self.data(err.elts[1], force=True):
                err.elts[1]._seen = True                   # type: ignore[attr-defined]
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in ("update", "setdefault", "__setitem__", "__ior__") \
                and isinstance(f.value, ast.Name) and f.value.id in self.data_names[-1]:
            lit = node.args[0] if f.attr in ("update", "__ior__") and len(node.args) == 1 and not node.keywords \
                else None
            if lit is not None and isinstance(lit, ast.Dict) and self.data(lit, force=True):
                lit._seen = True                           # type: ignore[attr-defined]
            else:
                self.bad(node, f"{ast.unparse(node)} — в данные отказа ключи только явно: d[\"ключ\"] = …")
        if name in BUILDERS:
            self.builder(node, *BUILDERS[name])
        self.generic_visit(node)

    def builder(self, node: ast.Call, why_at: int, want_at: int) -> None:
        args: list[ast.expr] = []
        for a in node.args:
            if isinstance(a, ast.Starred):
                if isinstance(a.value, (ast.Tuple, ast.List)):
                    args += a.value.elts
                else:
                    self.bad(a, f"{ast.unparse(a)} — аргументы отказа только явно")
                    return
            else:
                args.append(a)
        if any(k.arg is None for k in node.keywords):
            self.bad(node, f"{ast.unparse(node)} — аргументы отказа только явно")
            return
        kw = {k.arg: k.value for k in node.keywords}
        if args:
            self.other("path", args[0])
        for at, key in ((why_at, "why"), (want_at, "want")):
            value = args[at] if len(args) > at else kw.get(key)
            if value is not None:
                self.other(key, value)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        t = node.target
        if isinstance(t, ast.Name) and t.id in self.data_names[-1]:
            if isinstance(node.value, ast.Dict) and self.data(node.value, force=True):
                node.value._seen = True                    # type: ignore[attr-defined]
            else:
                self.bad(node, f"{ast.unparse(node)} — в данные отказа ключи только явно")
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        t = node.target
        if isinstance(t, ast.Name) and t.id in self.data_names[-1] and node.value is not None \
                and self.data(node.value, force=True):
            node.value._seen = True                        # type: ignore[attr-defined]
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id in self.data_names[-1] and self._from_wire(t) \
                    and ast.unparse(node.value) in FROM_WIRE[(self.classes[-1], self.funcs[-1].name)][1]:
                for n in ast.walk(node.value):
                    n._seen = True                         # type: ignore[attr-defined]
            elif isinstance(t, ast.Name) and t.id in self.data_names[-1] and self.data(node.value, force=True):
                node.value._seen = True                    # type: ignore[attr-defined]
            if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) \
                    and isinstance(t.slice.value, str):
                key = t.slice.value
                if key == "why" or (isinstance(t.value, ast.Name) and t.value.id in self.data_names[-1]):
                    self.other(key, node.value)
        self.generic_visit(node)


def _data_names(scope: ast.AST, in_error_class: bool = False) -> set[str]:
    """Имена словарей отказа в области (модуль или функция, без вложенных):
    переданные в `ApiError`/`RemoteError`, получившие `["why"]` или словарь с
    `why`. Собираются заранее: словарь, ставший данными отказа ниже по тексту
    (`data["detail"] = …`, потом `raise ApiError(…, data)`), — тоже данные."""
    out: set[str] = set()
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        stack.extend(ast.iter_child_nodes(n))
        if isinstance(n, ast.Call) and _error_ctor(n, in_error_class):
            arg = n.args[1] if len(n.args) > 1 else next((k.value for k in n.keywords if k.arg == "data"), None)
            if isinstance(arg, ast.Name):
                out.add(arg.id)
        elif isinstance(n, ast.Call) and _call_name(n) == "Outcome":
            err = next((k.value for k in n.keywords if k.arg == "error"), None)
            if isinstance(err, ast.Tuple) and len(err.elts) == 2 and isinstance(err.elts[1], ast.Name):
                out.add(err.elts[1].id)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) \
                        and isinstance(t.slice, ast.Constant) and t.slice.value == "why":
                    out.add(t.value.id)
                pairs = _Scan._pairs(n.value)
                if isinstance(t, ast.Name) and pairs is not None and any(k == "why" for k, _ in pairs):
                    out.add(t.id)
    return out


def bad_reasons(src: str, module: str | None = None) -> list[str]:
    """«строка: значение» каждой причины и каждого значения данных отказа не по
    правилу; `module` — имя модуля файла (исключение перевыпуска — только у errors)."""
    tree = ast.parse(src)
    scan = _Scan(tree, module)
    scan.visit(tree)
    return scan.out


def _proto() -> list[Path]:
    return [p for p in sorted((PKG / "proto").rglob("*.py")) if "__pycache__" not in p.parts]


def test_every_refusal_reason_in_proto_is_a_code_word():
    bad = [f"{p.relative_to(ROOT)}:{hit}" for p in _proto()
           for hit in bad_reasons(p.read_text(encoding="utf-8"), module_name(p))]
    assert not bad, f"{RULE}:\n" + "\n".join(bad)


def test_the_scan_has_something_to_check():
    """Сторож не пуст: причины в proto находятся (иначе он зелёный по пустоте)."""
    src = "\n".join(p.read_text(encoding="utf-8") for p in _proto())
    assert src.count('"why"') >= 5 and "invalid(" in src


@pytest.mark.parametrize("line, bad", [
    ('raise ApiError("frame", {"why": "meta_extra"})', False),
    ('raise invalid(path, "not_listed")', False),
    ('raise invalid(path, why="type", want="str")', False),
    ('raise ApiError("frame", {"why": "params — объект"})', True),
    ('raise ApiError("frame", {"why": "no such fd"})', True),
    ('raise ApiError("frame", {"why": "Meta"})', True),
    ('raise ApiError("frame", {"why": f"fd_{n}"})', True),
    ('raise ApiError("frame", {"why": "fd_" + str(n)})', True),
    ('raise ApiError("frame", {**data, "why": "нет поля"})', True),
    ('raise invalid(path, "нужен объект")', True),
    ('raise invalid(path, why=f"type {name}")', True),
    ('x = {"path": "$", "want": "нужен объект"}', False),          # без why и не в ApiError — не отказ
])
def test_the_guard_catches_phrases_and_spares_code_words(line, bad):
    """Сторож сторожа: кириллица, пробел, заглавные, f-строка и склейка ловятся;
    кодовое слово и другие ключи вне данных отказа — нет."""
    assert bool(bad_reasons(line + "\n")) is bad, (line, bad_reasons(line + "\n"))


# шесть обходов третьего ревью и их родня
@pytest.mark.parametrize("src", [
    'raise ApiError("frame", dict(why="фраза с пробелом"))',
    'raise ApiError("frame", dict(path="$", why="нет поля"))',
    'data = {}\ndata["why"] = "фраза"\nraise ApiError("frame", data)',
    'def f(e):\n    data = {"why": "io"}\n    data["detail"] = str(e)\n    raise ApiError("failed", data)',
    'raise invalid(path, "type", "нужен объект")',
    'raise invalid(path, "type", want="нужен объект")',
    'raise invalid(path, "type", f"тип {name}")',
    'raise invalid(f"$.{str(e)}", "extra_arg")',
    'raise ApiError("failed", {"why": "io", "detail": str(e)})',
    'def f(e):\n    data = {}\n    data["detail"] = str(e)\n    raise ApiError("failed", data)',
    'def f(e):\n    data = {"why": "io"}\n    data["os"] = str(e)\n    raise ApiError("failed", data)',
    'raise ApiError("failed", {"why": "io", "detail": str(e)[:120]})',
    'raise ApiError("failed", {"why": "io", "detail": repr(e)})',
    'raise ApiError("failed", {"why": "io", "detail": "диск переполнен"})',
    'raise ApiError("failed", {"why": "io", "detail": f"{e}"})',
    'raise ApiError("failed", {"why": "io", "detail": "{}".format(e)})',
    'raise ApiError("failed", {"why": "io", "os": str(e)})',
    'raise ApiError("failed", {"detail": str(e)})',
    'raise RemoteError("failed", data={"detail": "нет связи"}, via=v)',
    'raise invalid(*("p", "нет поля"))',
    'raise invalid(*["p", "нет поля"])',
    'raise invalid(*args)',
    'raise invalid(**kw)',
    'WHY = "нет поля"\nraise ApiError("frame", {"why": WHY})',
    'WHY: str = "нет поля"\nraise invalid(path, WHY)',
    'WANT = "нужен объект"\nraise invalid(path, "type", WANT)',
    'DETAIL = "диск переполнен"\nraise ApiError("failed", {"why": "io", "detail": DETAIL})',
    'def f(why):\n    raise ApiError("frame", {"why": why})',
    'def f():\n    why = pick()\n    raise ApiError("frame", {"why": why})',
    'raise ApiError("frame", {"why": e.data["why"]})',
    'raise ApiError("frame", {"why": WHY_TABLE[n]})',
    # белый список значений: сырое с провода, атрибуты исключения, слитые чужие данные
    'def f(extra):\n    raise ApiError("frame", {"why": "meta_extra", "key": sorted(extra)[0]})',
    'def f(key):\n    raise ApiError("frame", {"why": "x", "key": key})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "io", "detail": e.strerror})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "io", "file": e.filename})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "io", "d": e.args[0]})',
    'def f(raw):\n    raise ApiError("failed", {"why": "x", "tail": raw.decode()})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", **e.data})',
    'def f(e):\n    raise ApiError("failed", {**e.data, "why": "x"})',
    'def f(e):\n    raise ApiError("failed", dict(e.data))',
    'def f(e):\n    raise ApiError("failed", dict(**e.data, why="x"))',
    'def f(e):\n    raise ApiError(e.name, e.data)',
    'def f(e):\n    raise ApiError("failed", {k: v for k, v in e.data.items()})',
    'def f(e):\n    d = dict(e.data)\n    raise ApiError("failed", d)',
    'def f(e):\n    d = {"why": "x"}\n    d.update(e.data)\n    raise ApiError("failed", d)',
    'def f(e):\n    d = {"why": "x"}\n    d |= e.data\n    raise ApiError("failed", d)',
    'def f():\n    d = {"why": "x"}\n    d.update({"hint": "Bad phrase"})\n    raise ApiError("failed", d)',
    'def f(e):\n    d = {"why": "x"}\n    d["tail"] = e.tail\n    raise ApiError("failed", d)',
    'def f(e):\n    raise ApiError("failed", data={"why": "x", "tail": e.tail})',
    'def f(e):\n    return Outcome(error=(e.name, dict(e.data)))',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": "%s" % e})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": [str(e)]})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": {"text": str(e)}})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "m": e.a if e else 1})',
    'def f(e):\n    raise ApiError("failed", {"why": e.data.get("why")})',
    'def f(e):\n    raise ApiError("failed", {"why": "x", "cause": e.data.get("why", "")})',
    'raise ApiError("version", {"v": self._v, "build": self._build[:12]})',
    'raise RemoteError(name, {"op": label[:64], "why": "io"}, via=v)',
    'raise ApiError("x", {"why": "x", "n": len(x) + "a"})',
    'MAX = "много"\nraise ApiError("limit", {"why": "line", "max": MAX})',
    # путь — без среза значения с провода; текст системы — только str(имя)[:N]
    'raise invalid(f"$.{str(key)[:64]}", "extra_arg")',
    'raise invalid(f"$.{key.decode()}", "extra_arg")',
    'def f(e):\n    raise ApiError("unavailable", {"why": "x", "os": e.args[0][:120]})',
    'def f(e):\n    raise ApiError("unavailable", {"why": "x", "os": e.strerror})',
], ids=lambda s: s.splitlines()[-1][:60])
def test_the_guard_catches_the_review_bypasses(src):
    """Сторож сторожа: фраза через `dict(...)`, через запись по ключу, третьим
    аргументом `invalid`, текст исключения под чужим ключом или необрезанным под
    `os`, развёрнутые аргументы, константа модуля с фразой, причина из
    переменной, которую статически не проверить, сырое значение с провода и
    атрибуты исключения вне белого списка, влитые чужие данные (`**`,
    `dict(…)`, `update`, `|=`), срез вместо `clip` — каждое ловится."""
    assert bad_reasons(src + "\n"), f"не пойман обход:\n{src}"


@pytest.mark.parametrize("src", [
    'WHY = "missing_field"\nraise ApiError("frame", {"why": WHY})',
    'WANT = "object"\nraise invalid(path, "type", WANT)',
    'raise invalid(*("p", "missing_field"))',
    'raise invalid(path, "type", cls.__name__)',
    'raise invalid(path, "type", name)',
    'raise invalid(f"{path}.{name}", "missing_field")',
    'raise ApiError("invalid", {"path": f"$.{name}", "why": "no_such_fd"})',
    'raise RemoteError("unavailable", {"why": "connect", "os": str(e)[:120]}, via=via)',
    'raise ApiError("failed", {"why": "io", "os": clip(e, 120)})',
    'raise ApiError("frame", {"why": "meta_extra", "key": clip(sorted(extra)[0])})',
    'raise ApiError("busy", {"retry": True, "why": "executor"})',
    'from awgbot.proto.frame import MAX_LINE\nraise ApiError("limit", {"why": "line", "max": MAX_LINE})',
    'from awgbot.proto import frame\nraise ApiError("limit", {"why": "batch_size", "max": frame.MAX_BATCH})',
    'MAX: Final[int] = 1 << 20\nraise ApiError("limit", {"why": "line", "max": MAX})',
    'raise ApiError("limit", {"why": "line", "max": 2 * len(buf) + 1, "n": -1})',
    'raise invalid(f"$.{clip(key)}", "extra_arg")',
    'raise ApiError("invalid", {**invalid(path, "below_min").data, "min": lo})',
    'raise ApiError("unavailable", {"via": clip(e.via), "code": e.name})',
    'raise ApiError("internal", {"rid": rid})',
    'raise ApiError("timeout", {"op": "batch", "ms": limit})',
    'raise RemoteError(name, {"op": clip(label), "why": "io", "os": str(e)[:120]}, via=self._via)',
    'def f():\n    data = {"why": "io"}\n    data["n"] = len(x)\n    data.update({"retry": True})\n'
    '    raise ApiError("busy", data)',
    'def invalid(path, why, want=None):\n'
    '    data = {"path": path if len(path) <= 160 else "…" + path[-159:], "why": why}\n'
    '    if want is not None:\n        data["want"] = want\n    return ApiError("invalid", data)',
    'log.warning("не удалось: %s", str(e))',
    'msg = {"text": "обычная строка не отказа"}',
], ids=lambda s: s.splitlines()[-1][:60])
def test_the_guard_spares_code_words_names_and_trimmed_system_text(src):
    """Сторож сторожа: константа с кодовым словом (и константа proto,
    импортированная по имени или модулем), целое выражение, развёрнутый литерал
    с кодовым словом, имя типа, путь из имён полей и `clip`, текст ошибки
    системы `str(e)[:N]` под `os`, значения с провода через `clip`, данные
    `invalid(…).data`, короткий перечень своих значений, сам `invalid` со
    своими параметрами и строки вне данных отказа — не попадание."""
    assert bad_reasons(src + "\n") == [], (src, bad_reasons(src + "\n"))


_REISSUE = textwrap.dedent("""\
    class ApiError(Exception):
        def copy(self):
            return ApiError(self.name, self.data)

        def from_neighbour(self):
            return ApiError(self.name, {**self.data, "remote": True})


    class RemoteError(ApiError):
        @classmethod
        def of(cls, error, via):
            return cls(error.name, error.data, via=via) and RemoteError(error.name, error.data, via=via)
    """)


def test_reissue_methods_are_allowed_only_in_the_errors_module():
    """Перевыпуск отказа — методами класса отказа в errors.py: там свои
    `self.data` и данные параметра-отказа `RemoteError.of` законны; тот же
    текст в другом модуле proto — нарушение (пусть зовут методы)."""
    assert bad_reasons(_REISSUE, "awgbot.proto.errors") == []
    other = bad_reasons(_REISSUE, "awgbot.proto.dispatch")
    assert len(other) == 4, other                          # copy, from_neighbour, of: cls(…) и RemoteError(…)


@pytest.mark.parametrize("src", [
    # не метод класса отказа / не self / не тот параметр / влито с фразой
    'def copy(self):\n    return ApiError(self.name, self.data)',
    'class Other:\n    def copy(self):\n        return ApiError(self.name, self.data)',
    'class ApiError(Exception):\n    def copy(self, other):\n        return ApiError(other.name, other.data)',
    'class ApiError(Exception):\n    @classmethod\n    def make(self, e):\n        return ApiError(e.name, self.data)',
    'class ApiError(Exception):\n    def tag(self):\n        return ApiError(self.name, {**self.data, "note": "фраза тут"})',
    'class ApiError(Exception):\n    def tag(self, e):\n        return ApiError(self.name, {**e.data, "remote": True})',
    'class RemoteError(ApiError):\n    @classmethod\n    def of(cls, error, via):\n'
    '        return RemoteError(error.name, {**error.data}, via=via)',
    'class RemoteError(ApiError):\n    @classmethod\n    def other(cls, error, via):\n'
    '        return RemoteError(error.name, error.data, via=via)',
], ids=lambda s: s.splitlines()[-1].strip()[:60])
def test_reissue_exception_is_exactly_that_narrow(src):
    """Сторож сторожа: исключение не шире названного — функция вне класса,
    чужой класс, чужой параметр, `self.data` в методе класса, влитые с фразой
    или чужие данные, `**error.data` в `of`, другой метод `RemoteError` — ловятся
    и в errors.py."""
    assert bad_reasons(src + "\n", "awgbot.proto.errors"), src


_FROM_WIRE = textwrap.dedent("""\
    class ApiError(Exception):
        @classmethod
        def from_wire(cls, code, message, data):
            name = NAMES.get(code) if isinstance(code, int) and not isinstance(code, bool) else None
            payload = dict(data) if isinstance(data, dict) else {}
            if name is None:
                payload = {"code": code, "message": message, **payload}
                name = "internal"
            return cls(name, payload)
    """)


def test_from_wire_is_the_only_wire_entry_and_is_pinned_word_for_word():
    """Отказ соседа входит с провода только через `ApiError.from_wire` в errors.py:
    его тело законно дословно; второй classmethod с тем же телом, тот же метод в
    другом модуле, правка тела и новое в нём — нарушение."""
    assert bad_reasons(_FROM_WIRE, "awgbot.proto.errors") == []
    twin = _FROM_WIRE.replace("def from_wire(", "def from_peer(")
    assert bad_reasons(twin, "awgbot.proto.errors"), "второй вход с провода под другим именем"
    assert bad_reasons(_FROM_WIRE, "awgbot.proto.dispatch"), "тот же метод в другом модуле"
    edited = _FROM_WIRE.replace('"message": message,', '"message": message, "tail": str(data),')
    assert bad_reasons(edited, "awgbot.proto.errors"), "правка тела снова судится"
    extra = _FROM_WIRE.replace("        return cls(name, payload)",
                               '        raise cls("frame", {"why": "фраза"})\n        return cls(name, payload)')
    assert extra != _FROM_WIRE
    assert bad_reasons(extra, "awgbot.proto.errors"), "новое в from_wire судится как везде"


@pytest.mark.parametrize("src", [
    'class ApiError(Exception):\n    @classmethod\n    def make(cls, e):\n        return cls("failed", {"why": "фраза"})',
    'class ApiError(Exception):\n    @classmethod\n    def make(cls, e):\n        return cls("failed", e.data)',
    'class ApiError(Exception):\n    def again(self, e):\n        return type(self)(self.name, {**e.data})',
    'class RemoteError(ApiError):\n    @classmethod\n    def of(cls, error, via):\n'
    '        return cls(error.name, {**error.data, "x": "a b"}, via=via)',
], ids=lambda s: s.splitlines()[-1].strip()[:60])
def test_cls_and_type_self_are_error_constructors_inside_error_classes(src):
    """Внутри классов отказа `cls(…)` и `type(self)(…)` — конструктор отказа:
    новое там судится, а не проходит мимо."""
    assert bad_reasons(src + "\n", "awgbot.proto.errors"), src


def test_cls_outside_error_classes_is_not_a_refusal():
    src = 'class Page:\n    @classmethod\n    def of(cls, items):\n        return cls(items, {"note": "любой текст"})\n'
    assert bad_reasons(src, "awgbot.proto.types") == []
