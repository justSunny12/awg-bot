"""Сторожа-потолки: договор называет вещи типами — «голых» строк и словарей в нём не прибавляется.

Тип договора — это то, что клиент может проверить и на что может опереться: перечень слов
(`Literal`), свой тип (`NewType`, класс), строка с пределом (`Annotated[str, Max(…)]`). Строка
«как есть» и словарь «ключ — что придётся» — договор, которого нет: его знают только тело и
тот экран, что читает ответ. Два счёта:

- поля типов в `awgbot/agent/**/model.py` — перечень «файл число»
  `tests/fixtures/arch_down_model_bare_types.txt`. Поле — аннотация в теле класса (датакласс,
  `TypedDict`, `NamedTuple`, протокол) и поле функциональной формы (`TypedDict("X", {…})`,
  `NamedTuple("X", […])`, `make_dataclass`). В счёт идёт поле, в аннотации которого после
  раскрытия псевдонимов (своего файла и взятых импортом из дерева, на любую глубину) есть:
  `str` без предела — сам, под `Optional`, в объединении `| None`, элементом списка или
  кортежа; `Annotated[str, …]` без `Max(…)`; словарь (`dict`, `Mapping` и родня) с ключом
  или значением из «голой» строки или `Any`; `Any` и `object` под любым именем
  (`typing.Any`, `from typing import Any as X`, `X = Any`). Значение по умолчанию и
  `field(default=…)` счёта не меняют; поля предка, объявленного не в файле типов, считаются
  у наследника;
- словари со строковыми ключами в экранах бота `awgbot/bot/screens/**` — перечень «файл число»
  `tests/fixtures/arch_down_screen_dicts.txt`: каждый строковый ключ литерала `{…}`, `dict(k=…)`,
  записи `x["k"] = …`, `x.update(k=…)`, `x.setdefault("k", …)` и каждое превращение ответа в
  словарь целиком (`asdict`, `_asdict`, `vars`, `__dict__`, перебор `fields(…)`). Экран читает
  ответ агента типом договора; словарь прежней сборки, собранный из ответа для прежних
  текстов, — второй договор без типа, который знают только экран и его текст.

Вне сторожей: подписи операций в `api.py` (их смотрит mypy), типы, собранные вызовом
(`eval`, строка-аннотация из переменной), словари экранов с ключами не литералом
(`{row.id: …}` — отображение по номеру, не прежняя сборка).

Цена ошибки: новое слово состояния шлюза или новая строка карточки слота появляется в теле
модуля и в тексте бота, а договор между ними остаётся прежним `str` — проверка типов и
кодек молчат, второй интерфейс получает значение, о котором не знает. Всё только убывает.
"""
from __future__ import annotations

import ast
from typing import Mapping

import pytest

from tests.archkit import ROOT, Place, _relative, counted_list_problems, last_name, planted, product_trees

pytestmark = pytest.mark.unit

AGENT = "awgbot/agent/"
SCREENS = "awgbot/bot/screens/"
MODEL_LIST = ROOT / "tests" / "fixtures" / "arch_down_model_bare_types.txt"
SCREEN_LIST = ROOT / "tests" / "fixtures" / "arch_down_screen_dicts.txt"

STR, DICT, ANY = "str", "словарь", "Any"
_LIMITS = frozenset({"Max"})                            # метка предела длины строки
_DICTS = frozenset({"dict", "Dict", "Mapping", "MutableMapping", "OrderedDict", "defaultdict"})
_ANY = frozenset({"Any", "object"})
_OPAQUE = frozenset({"Literal", "NewType", "TypeVar"})   # внутрь не смотрим: перечень слов и свой тип
_FUNCTIONAL = frozenset({"TypedDict", "NamedTuple", "make_dataclass"})
_STD = ("typing", "typing_extensions", "collections", "builtins", "dataclasses")
_WHOLE = frozenset({"asdict", "_asdict", "vars", "fields"})
_DEPTH = 12


def is_model(rel: str) -> bool:
    return rel.startswith(AGENT) and rel.endswith("/model.py")


class Types:
    """Что стоит за именем типа в файле: псевдоним своего файла, импорт из дерева, имя `typing`."""

    def __init__(self, trees: Mapping[str, ast.Module]) -> None:
        self.trees = trees
        self._names: dict[str, dict[str, tuple[str, object]]] = {}

    def _file(self, module: str) -> str | None:
        base = module.replace(".", "/")
        return next((c for c in (f"{base}.py", f"{base}/__init__.py") if c in self.trees), None)

    def names(self, rel: str) -> dict[str, tuple[str, object]]:
        """Имя → `("std", настоящее имя)`, `("from", (файл, имя))`, `("module", модуль)`,
        `("alias", выражение)` или `("class", узел)`."""
        if rel in self._names:
            return self._names[rel]
        out: dict[str, tuple[str, object]] = {}
        tree = self.trees[rel]
        pkg = ".".join(rel.split("/")[:-1])
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                head = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
                for a in n.names:
                    if head.split(".")[0] in _STD:
                        out[a.asname or a.name] = ("std", a.name)
                    elif self._file(head) is not None:
                        out[a.asname or a.name] = ("from", (self._file(head), a.name))
            elif isinstance(n, ast.Import):
                for a in n.names:
                    out[a.asname or a.name.split(".")[0]] = ("module", a.name if a.asname else a.name.split(".")[0])
        for st in tree.body:
            if isinstance(st, ast.ClassDef):
                out[st.name] = ("class", st)
            elif isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
                out[st.targets[0].id] = ("alias", st.value)
            elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.value is not None:
                out[st.target.id] = ("alias", st.value)
            elif isinstance(st, ast.TypeAlias) and isinstance(st.name, ast.Name):
                out[st.name.id] = ("alias", st.value)
        self._names[rel] = out
        return out

    def real(self, rel: str, node: ast.expr) -> str:
        """Настоящее имя из `typing` и встроенных (`Any`, `Annotated`, `dict`, `str`) — сквозь
        `import … as`, `typing.X`, псевдоним; не оно — пусто."""
        if isinstance(node, ast.Attribute):
            b = self.names(rel).get(last_name(node.value)) if isinstance(node.value, ast.Name) else None
            return node.attr if b is not None and b[0] == "module" and str(b[1]).split(".")[0] in _STD else ""
        if not isinstance(node, ast.Name):
            return ""
        b = self.names(rel).get(node.id)
        if b is None:
            return node.id
        return str(b[1]) if b[0] == "std" else ""

    def bare(self, rel: str, node: ast.expr | None, depth: int = 0) -> set[str]:
        """Чем аннотация «голая»: `str`, «словарь», `Any`; пусто — названа типами."""
        if node is None or depth > _DEPTH:
            return set()
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, str):
                return set()
            try:
                return self.bare(rel, ast.parse(node.value, mode="eval").body, depth + 1)
            except SyntaxError:
                return set()
        if isinstance(node, ast.BinOp):
            return self.bare(rel, node.left, depth + 1) | self.bare(rel, node.right, depth + 1)
        if isinstance(node, (ast.Tuple, ast.List)):
            return set().union(*(self.bare(rel, e, depth + 1) for e in node.elts)) if node.elts else set()
        if isinstance(node, ast.Subscript):
            head = self.real(rel, node.value)
            args = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
            if head in _OPAQUE:
                return set()
            if head == "Annotated":
                inner = self.bare(rel, args[0], depth + 1)
                limited = any(isinstance(m, ast.Call) and last_name(m.func) in _LIMITS for m in args[1:])
                return inner - {STR} if limited else inner
            found = set().union(*(self.bare(rel, a, depth + 1) for a in args))
            if head in _DICTS:
                return ({DICT} if found & {STR, ANY} else set()) | (found - {STR, ANY})
            return found | self.bare(rel, node.value, depth + 1) if not head else found
        if isinstance(node, ast.Call):
            return set()                                     # NewType("X", str), TypeVar(…) — свой тип
        if isinstance(node, (ast.Name, ast.Attribute)):
            head = self.real(rel, node)
            if head == "str":
                return {STR}
            if head in _ANY:
                return {ANY}
            if head in _DICTS:
                return {DICT}
            if head or not isinstance(node, ast.Name):
                return set()
            b = self.names(rel)[node.id]
            if b[0] == "alias":
                return self.bare(rel, b[1], depth + 1)       # type: ignore[arg-type]
            if b[0] == "from":
                other, name = b[1]                           # type: ignore[misc]
                return self.bare(other, ast.Name(id=name, ctx=ast.Load()), depth + 1)
        return set()

    def klass(self, rel: str, node: ast.expr, depth: int = 0) -> tuple[str, ast.ClassDef] | None:
        """Класс, названный выражением, и файл, где он объявлен."""
        if not isinstance(node, ast.Name) or depth > _DEPTH:
            return None
        b = self.names(rel).get(node.id)
        if b is None:
            return None
        if b[0] == "class":
            return rel, b[1]                                 # type: ignore[return-value]
        if b[0] == "alias" and isinstance(b[1], ast.expr):
            return self.klass(rel, b[1], depth + 1)
        if b[0] == "from":
            other, name = b[1]                               # type: ignore[misc]
            return self.klass(other, ast.Name(id=name, ctx=ast.Load()), depth + 1)
        return None


def _functional(node: ast.AST) -> list[tuple[str, ast.expr]]:
    """Поля функциональной формы: `TypedDict("X", {"a": T})`, `NamedTuple("X", [("a", T)])`."""
    if not (isinstance(node, ast.Call) and last_name(node.func) in _FUNCTIONAL and len(node.args) > 1):
        return []
    spec = node.args[1]
    if isinstance(spec, ast.Dict):
        return [(str(getattr(k, "value", "?")), v) for k, v in zip(spec.keys, spec.values) if k is not None]
    if isinstance(spec, (ast.List, ast.Tuple)):
        return [(str(getattr(e.elts[0], "value", "?")), e.elts[1]) for e in spec.elts
                if isinstance(e, (ast.Tuple, ast.List)) and len(e.elts) >= 2]
    return []


def bare_fields(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Поля типов договора с «голой» строкой, словарём или `Any`."""
    types = Types(trees)
    out = []

    def fields(rel: str, cls: ast.ClassDef, at: int, seen: set[int]) -> None:
        if id(cls) in seen:
            return
        seen.add(id(cls))
        for st in cls.body:
            if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                found = types.bare(rel, st.annotation)
                if found:
                    out.append(Place(model, at or st.lineno, f"{cls.name}.{st.target.id}: {', '.join(sorted(found))}"))
        for base in cls.bases:                               # поля предка не из файла типов — у наследника
            home = types.klass(rel, base)
            if home is not None and not is_model(home[0]):
                fields(home[0], home[1], at or cls.lineno, seen)

    for model, tree in trees.items():
        if not is_model(model):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                fields(model, node, 0, set())
            for name, ann in _functional(node):
                found = types.bare(model, ann)
                if found:
                    out.append(Place(model, ann.lineno, f"{name}: {', '.join(sorted(found))}"))
    return out


# ── словари экранов ─────────────────────────────────────────────────────────

def _text_key(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def screen_dicts(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Строковые ключи словарей в экранах бота и превращения ответа в словарь целиком."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(SCREENS):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                out += [Place(rel, k.lineno, f'"{k.value}"') for k in node.keys if _text_key(k)]
            elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                out += [Place(rel, t.lineno, f'["{t.slice.value}"] =') for t in targets
                        if isinstance(t, ast.Subscript) and _text_key(t.slice)]
            elif isinstance(node, ast.Call):
                name = last_name(node.func)
                if name in ("dict", "update") and (name == "update" or isinstance(node.func, ast.Name)):
                    out += [Place(rel, node.lineno, f"{name}({k.arg}=…)") for k in node.keywords if k.arg]
                elif name == "setdefault" and node.args and _text_key(node.args[0]):
                    out.append(Place(rel, node.lineno, f'setdefault("{node.args[0].value}")'))
                elif name in _WHOLE:
                    out.append(Place(rel, node.lineno, f"{name}(…)"))
            elif isinstance(node, ast.Attribute) and node.attr == "__dict__":
                out.append(Place(rel, node.lineno, "__dict__"))
    return out


# ── потолки ─────────────────────────────────────────────────────────────────

def test_bare_strings_and_dicts_in_contract_types_only_go_down():
    grown, slack = counted_list_problems(bare_fields(product_trees()), MODEL_LIST)
    assert not grown, ("поле типа договора — «голая» строка, словарь или Any: назови перечнем слов (Literal), своим "
                       "типом или строкой с пределом (Annotated[str, Max(…)]):\n" + grown)
    assert not slack, slack


def test_string_keyed_dicts_in_bot_screens_only_go_down():
    grown, slack = counted_list_problems(screen_dicts(product_trees()), SCREEN_LIST)
    assert not grown, ("экран бота собирает словарь со строковыми ключами — читай ответ агента типом договора, "
                       "а текст — полями этого типа:\n" + grown)
    assert not slack, slack


# ── сторож видит подложенное ────────────────────────────────────────────────

def _lines(places: list[Place]) -> list[str]:
    return sorted(f"{p.file.split('/', 2)[2]}:{p.line} {p.what}" for p in places)


_MODEL = (
    "from __future__ import annotations\n"
    "import typing as t\n"
    "from dataclasses import dataclass, field\n"
    "from typing import Annotated, Any as Whatever, Literal, Mapping, NewType, Optional, TypedDict, NamedTuple\n"
    "from awgbot.proto.types import Max, Min, Moment\n"
    "from awgbot.agent.y.model import Loose, Name\n"
    "from awgbot.agent.x._base import Base\n"
    "State = Literal['on', 'off']\n"
    "Label = Annotated[str, Max(64)]\n"
    "Text = str\n"                                                          # 10
    "Free = Text\n"
    "Open = Annotated[str, Min(1)]\n"
    "Bag = dict[str, Whatever]\n"
    "Sid = NewType('Sid', str)\n"
    "@dataclass(frozen=True)\n"
    "class Good:\n"
    "    state: State\n"
    "    label: Label = ''\n"
    "    name: Name = ''\n"
    "    at: Moment | None = None\n"                                        # 20
    "    sid: Sid | None = None\n"
    "    rows: tuple[Label, ...] = ()\n"
    "    by_id: dict[int, Label] = field(default_factory=dict)\n"
    "    n: int = 0\n"
    "@dataclass(frozen=True)\n"
    "class Bad:\n"
    "    state: str\n"
    "    why: str | None = None\n"
    "    note: Optional[str] = None\n"
    "    kind: Free = ''\n"                                                 # 30
    "    code: Open = 'x'\n"
    "    rows: list[str] = field(default_factory=list)\n"
    "    pairs: tuple[tuple[Label, str], ...] = ()\n"
    "    bot: dict[str, str] = field(default_factory=dict)\n"
    "    extra: Bag = field(default_factory=dict)\n"
    "    raw: Whatever = None\n"
    "    any: t.Any = None\n"
    "    thing: object = None\n"
    "    by_name: Mapping[Label, 'str'] = field(default_factory=dict)\n"
    "    loose: Loose = ''\n"                                               # 40
    "    quoted: 'str | None' = None\n"
    "class Row(TypedDict):\n"
    "    name: str\n"
    "    label: Label\n"
    "class Child(Base):\n"
    "    own: Label = ''\n"
    "Pair = NamedTuple('Pair', [('a', str), ('b', Label)])\n"
    "Doc = TypedDict('Doc', {'title': Text, 'state': State})\n"
    "def helper(x: str) -> str:\n"
    "    y: str = x\n"                                                      # 50
    "    return y\n")


def test_the_guard_sees_bare_strings_dicts_and_any_behind_every_disguise():
    trees = planted(
        awgbot__agent__x__model=_MODEL,
        awgbot__agent__y__model="from typing import Annotated\nfrom awgbot.proto.types import Max\n"
                                "Name = Annotated[str, Max(64)]\nPlain = str\nLoose = Plain\n",
        awgbot__agent__x___base="from dataclasses import dataclass\n@dataclass\nclass Base:\n"
                                "    inherited: str = ''\n    fine: int = 0\n",
        awgbot__agent__x__ops="class NotAModel:\n    name: str\n",
        awgbot__bot__model="class NotAgent:\n    name: str\n")
    assert _lines(bare_fields(trees)) == sorted([
        f"x/model.py:27 Bad.state: {STR}", f"x/model.py:28 Bad.why: {STR}", f"x/model.py:29 Bad.note: {STR}",
        f"x/model.py:30 Bad.kind: {STR}", f"x/model.py:31 Bad.code: {STR}", f"x/model.py:32 Bad.rows: {STR}",
        f"x/model.py:33 Bad.pairs: {STR}", f"x/model.py:34 Bad.bot: {DICT}", f"x/model.py:35 Bad.extra: {DICT}",
        f"x/model.py:36 Bad.raw: {ANY}", f"x/model.py:37 Bad.any: {ANY}", f"x/model.py:38 Bad.thing: {ANY}",
        f"x/model.py:39 Bad.by_name: {DICT}", f"x/model.py:40 Bad.loose: {STR}", f"x/model.py:41 Bad.quoted: {STR}",
        f"x/model.py:43 Row.name: {STR}", f"x/model.py:45 Base.inherited: {STR}",
        f"x/model.py:47 a: {STR}", f"x/model.py:48 title: {STR}"])


def test_a_model_named_with_types_only_is_clean():
    trees = planted(awgbot__agent__x__model=_MODEL.split("@dataclass(frozen=True)\nclass Bad:")[0])
    assert bare_fields(trees) == []


def test_the_model_list_tells_a_new_bare_field_from_a_removed_one(tmp_path, monkeypatch):
    """Прибавилось поле — рост с файлом и строками; поле получило тип — «опусти потолок»."""
    import tests.archkit as kit
    monkeypatch.setattr(kit, "ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("awgbot/agent/x/model.py 2\n", encoding="utf-8")
    model = "class A:\n    a: str\n    b: str\n"
    assert counted_list_problems(bare_fields(planted(awgbot__agent__x__model=model)), path) == ("", "")
    grown, slack = counted_list_problems(bare_fields(planted(awgbot__agent__x__model=model + "    c: dict[str, str]\n")),
                                         path)
    assert grown == "  awgbot/agent/x/model.py: стало 3 при потолке 2 — новое место среди строк 2, 3, 4" and not slack
    grown, slack = counted_list_problems(bare_fields(planted(awgbot__agent__x__model="class A:\n    a: str\n")), path)
    assert not grown and slack == "  awgbot/agent/x/model.py: стало меньше — опусти потолок до 1 (записано 2) в list.txt"


def test_the_guard_sees_planted_string_keyed_dicts_in_bot_screens():
    trees = planted(
        awgbot__bot__screens__a="import dataclasses\nfrom dataclasses import asdict, fields\n"
                                "def state(card, ch):\n"
                                "    st = {'online': ch.online, 'cfg': {'gen': ch.cfg.gen}}\n"
                                "    st['ext_ip'] = card.ext_ip\n"
                                "    st.update(name=card.name, at=card.at)\n"
                                "    st.setdefault('keep', None)\n"
                                "    more = dict(seen=ch.seen)\n"
                                "    whole = dataclasses.asdict(card)\n"
                                "    again = {f.name: getattr(card, f.name) for f in fields(card)}\n"
                                "    return st, more, whole, again, vars(ch), ch.__dict__, card._asdict()\n"
                                "def fine(rows, card):\n"
                                "    by_id = {int(r.id): r for r in rows}\n"
                                "    by_id[card.slot] = card\n"
                                "    return by_id, dict(rows), card.rows[0], {}\n",
        awgbot__bot__handlers__b="def f(c):\n    return {'a': c.a}\n")
    assert [f"{p.line} {p.what}" for p in sorted(screen_dicts(trees))] == [
        '4 "cfg"', '4 "gen"', '4 "online"', '5 ["ext_ip"] =', "6 update(at=…)", "6 update(name=…)",
        '7 setdefault("keep")', "8 dict(seen=…)", "9 asdict(…)", "10 fields(…)", "11 __dict__", "11 _asdict(…)",
        "11 vars(…)"]


def test_the_screen_list_tells_a_new_key_from_a_removed_one(tmp_path, monkeypatch):
    """Новый ключ в словаре экрана — рост с файлом и строкой; словарь заменён типом — «сними строку»."""
    import tests.archkit as kit
    monkeypatch.setattr(kit, "ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("awgbot/bot/screens/a.py 2\n", encoding="utf-8")
    two = "def state(c):\n    return {'online': c.online,\n            'seen': c.seen}\n"

    def problems(src: str) -> tuple[str, str]:
        return counted_list_problems(screen_dicts(planted(awgbot__bot__screens__a=src)), path)

    assert problems(two) == ("", "")
    assert problems(two.replace("'seen': c.seen}", "'seen': c.seen,\n            'age': c.age}")) == (
        "  awgbot/bot/screens/a.py: стало 3 при потолке 2 — новое место среди строк 2, 3, 4", "")
    assert problems("def state(c):\n    return c\n") == (
        "", "  awgbot/bot/screens/a.py: больше не находится — сними строку из list.txt")
