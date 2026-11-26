"""Разбор данных отказа провода для сторожа причин (`tests5/arch/test_reasons.py`, правило — там)."""
from __future__ import annotations

import ast
import functools
import re
from pathlib import Path

from .paths import ROOT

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
        for key, value in pairs:
            self.other(key, value)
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
                setattr(arg, "_seen", True)
        if name == "Outcome":
            err = next((k.value for k in node.keywords if k.arg == "error"), None)
            if isinstance(err, ast.Tuple) and len(err.elts) == 2 and self.data(err.elts[1], force=True):
                setattr(err.elts[1], "_seen", True)
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in ("update", "setdefault", "__setitem__", "__ior__") \
                and isinstance(f.value, ast.Name) and f.value.id in self.data_names[-1]:
            lit = node.args[0] if f.attr in ("update", "__ior__") and len(node.args) == 1 and not node.keywords \
                else None
            if lit is not None and isinstance(lit, ast.Dict) and self.data(lit, force=True):
                setattr(lit, "_seen", True)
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
                setattr(node.value, "_seen", True)
            else:
                self.bad(node, f"{ast.unparse(node)} — в данные отказа ключи только явно")
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        t = node.target
        if isinstance(t, ast.Name) and t.id in self.data_names[-1] and node.value is not None \
                and self.data(node.value, force=True):
            setattr(node.value, "_seen", True)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id in self.data_names[-1] and self._from_wire(t) \
                    and ast.unparse(node.value) in FROM_WIRE[(self.classes[-1], self.funcs[-1].name)][1]:
                for n in ast.walk(node.value):
                    setattr(n, "_seen", True)
            elif isinstance(t, ast.Name) and t.id in self.data_names[-1] and self.data(node.value, force=True):
                setattr(node.value, "_seen", True)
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
