"""Сторожа-потолки: отказ модулей агента и службы хоста — кодом; «двойников договора» не прибавляется.

Сторож причин провода (`test_arch_reasons.py`) смотрит только `awgbot/proto/**`; отказы же
рождаются в модулях агента и в службе хоста. Здесь то же правило по существу — «причина —
кодовое слово, видимое статически; текста в данных отказа нет» — для `awgbot/agent/**` и
`awgbot/core/**`, перечнем «файл число» `down_refusal_data.txt` рядом.

Данные отказа — второй аргумент (или `data=`) `ApiError`/`RemoteError` и аргументы своих
сборщиков отказа: функций с параметром `why`, которые строят `ApiError` сами или через другой
сборщик (`failed(why, **data)`), — своих и взятых импортом. Словарь разбирается там, где
собран: литералом, `dict(…)`, именем с записями по ключу и `update`, вливанием `**`,
функцией того же файла. Место — значение, которое:
- под ключом `why` — не код: не литерал-слово, не константа (своя или взятая импортом из
  дерева, со значением-словом), не выбор из них, не параметр `why` самого сборщика (он
  судится у вызовов сборщика: по имени в своём файле и в файлах, взявших его импортом) и не
  значение, чей источник объявлен `Literal` кодовых слов — поле носителя, ответ функции,
  выбор из таблицы (`tests5/kit/arch/typed_codes.py`, там же узкое правило «код соседа»);
- под любым другим ключом — текст: `str(…)`, `repr`, `.format`, `.join`, f-строка, `%`,
  срез текста, литерал-фраза (пробел или не латиница) — в том числе присвоенный имени выше;
  под ключами текста ошибки системы (`os`, `tail`, `detail`) обрезанный текст (`str(e)[:N]`,
  `clip(…)`, `tail(…)`, `sys_text(…)`, `errno_word(…)`) — не нарушение, если в нём нет
  литерала-фразы; под ключом `path` путь по правилу `proto` — литералы без пробелов, имена,
  атрибуты, склейка и f-строка из них, выбор, срез самого пути, обрезка — не нарушение;
- влито целиком, и что в нём — не видно (`**e.data`, `dict(e.data)`, имя чужого словаря);
  параметр `**data` самого сборщика не в счёт — его наполнение судится у вызовов.

Вне сторожа: значения без признаков текста (имя, атрибут, число) — статически не узнать,
что в них; словари с ключом `why`, которые не уходят в отказ (записи состояния, ответы).

Второй счёт — «двойники договора»: слой, который повторяет условия тела «в том же порядке».
Файлы с `contract` в имени под `awgbot/agent/**` и `awgbot/core/**` — закрытый перечень в
тесте; слова о повторе («в том же порядке, что / в каком / и теми же…», «тот же порядок»,
«те же условия», «теми же шагами / проверками», «тем же чтениям») в комментариях и
докстрингах тех же деревьев, в том числе через перенос строки, — перечень «файл число»
`down_contract_twins.txt` рядом. «В том же порядке» без сравнения (порядок
элементов ответа) — не в счёт.

Цена ошибки: слова отказа («идёт автоматическое переключение…») рождаются в агенте и едут в
чат ключом `detail` — вычитка меняет их в модуле, второй интерфейс получает русскую прозу и
текст исключения с путями хоста; новое условие отказа дописывают в тело и забывают в
двойнике — кнопка отвечает «можно», а действие отказывает. Всё только убывает.
"""
from __future__ import annotations

import ast
import re
from typing import Mapping


from tests5.kit.arch import (ROOT, Flow, Place, _relative, counted_list_problems, flow_of, last_name, planted,
                           product_trees, reach, shape_of)
from tests5.kit.arch.typed_codes import typed_code


SCOPE = ("awgbot/agent/", "awgbot/core/")
DATA_LIST = ROOT / "tests5" / "arch" / "down_refusal_data.txt"
TWINS_LIST = ROOT / "tests5" / "arch" / "down_contract_twins.txt"

# файлы-двойники договора — только убывает; сейчас ни одного
TWIN_FILES: frozenset[str] = frozenset()

_ERRORS = frozenset({"ApiError", "RemoteError"})
_WORD = re.compile(r"[a-z][a-z0-9_]*")
_TEXT_CALLS = frozenset({"str", "repr", "format", "join", "format_exc", "format_exception", "strerror"})
_SYSTEM_KEYS = frozenset({"os", "tail", "detail"})        # ключи текста ошибки системы
_TRIMMERS = frozenset({"clip", "tail", "errno_word", "sys_text"})
_SAME = re.compile(r"в том же порядке(?= условий|,? (?:что|в каком|как у|и (?:по )?те))|тот же порядок|те же условия"
                   r"|теми же (?:шагами|проверками|чтениями)|тем же чтениям", re.IGNORECASE)

NOT_CODE, TEXT, PHRASE, WHOLE = "причина не кодом", "текст", "фраза", "влито целиком"


def _in_scope(rel: str) -> bool:
    return rel.startswith(SCOPE)


def _phrase(text: str) -> bool:
    return any(ch.isspace() or (ch.isalpha() and not ch.isascii()) for ch in text)


# ── сборщики отказа ─────────────────────────────────────────────────────────

class Builders:
    """Функции с параметром `why`, которые строят отказ: свои и взятые импортом."""

    def __init__(self, trees: Mapping[str, ast.Module]) -> None:
        self.trees = trees
        self._imports: dict[str, dict[str, tuple[str, str]]] = {}
        self.defs: dict[str, dict[str, ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        cand = {rel: {fn.name: [n for n in ast.walk(fn) if isinstance(n, ast.Call)]
                      for fn in shape_of(trees, rel).funcs if "why" in Flow.params(fn)}
                for rel in trees if _in_scope(rel)}
        fns = {rel: {fn.name: fn for fn in shape_of(trees, rel).funcs if fn.name in cand[rel]} for rel in cand}
        for _ in range(3):                                   # сборщик через сборщик — до трёх звеньев
            for rel, calls in cand.items():
                for name, inner in calls.items():
                    if name not in self.defs.get(rel, {}) and any(
                            last_name(n.func) in _ERRORS or self.of(rel, n) is not None for n in inner):
                        self.defs.setdefault(rel, {})[name] = fns[rel][name]

    def _file(self, module: str) -> str | None:
        base = module.replace(".", "/")
        return next((c for c in (f"{base}.py", f"{base}/__init__.py") if c in self.trees), None)

    def imports(self, rel: str) -> dict[str, tuple[str, str]]:
        """Имя в файле → (файл дерева, имя в нём) для `from X import имя`."""
        if rel not in self._imports:
            out: dict[str, tuple[str, str]] = {}
            pkg = ".".join(rel.split("/")[:-1])
            for n in shape_of(self.trees, rel).froms:
                head = _relative(pkg, n.level, n.module) if n.level else (n.module or "")
                f = self._file(head)
                if f is not None:
                    out.update({a.asname or a.name: (f, a.name) for a in n.names})
            self._imports[rel] = out
        return self._imports[rel]

    def of(self, rel: str, call: ast.Call) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        """Сборщик отказа, который зовёт вызов; не сборщик — `None`."""
        name = last_name(call.func)
        if name in self.defs.get(rel, {}):
            return self.defs[rel][name]
        if isinstance(call.func, ast.Name) and name in self.imports(rel):
            other, real = self.imports(rel)[name]
            return self.defs.get(other, {}).get(real)
        return None

    def constant(self, rel: str, name: str, depth: int = 0) -> list[ast.expr] | None:
        """Значения константы уровня модуля — своей или взятой импортом; не константа — `None`."""
        found = [st.value for st in self.trees[rel].body
                 if (isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in st.targets))
                 or (isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.target.id == name
                     and st.value is not None)]
        found = [v for v in found if v is not None]
        if found:
            return found
        if name in self.imports(rel) and depth < 4:
            other, real = self.imports(rel)[name]
            return self.constant(other, real, depth + 1)
        return None


# ── суд над значениями ──────────────────────────────────────────────────────

def _var_keyword(flow: Flow, node: ast.expr) -> bool:
    """`**data` самого сборщика: параметр-словарь функции, в которой стоит узел."""
    scope = flow.scope(node)
    kw = getattr(getattr(scope, "args", None), "kwarg", None)
    return isinstance(node, ast.Name) and kw is not None and kw.arg == node.id


def _is_code(b: Builders, rel: str, flow: Flow, value: ast.expr, depth: int = 0) -> bool:
    if isinstance(value, ast.Constant):
        return isinstance(value.value, str) and _WORD.fullmatch(value.value) is not None
    if isinstance(value, ast.IfExp):
        return _is_code(b, rel, flow, value.body, depth) and _is_code(b, rel, flow, value.orelse, depth)
    if isinstance(value, ast.BoolOp):
        return all(_is_code(b, rel, flow, v, depth) for v in value.values)
    if isinstance(value, ast.Name) and depth < 4:
        if value.id == "why" and "why" in Flow.params(flow.scope(value)):
            return True                                      # параметр сборщика: судится у его вызовов
        consts = b.constant(rel, value.id)
        if consts is not None and flow.sources(value) == [value]:
            return all(_is_code(b, rel, flow, c, depth + 1) for c in consts)
        srcs = flow.sources(value)
        return srcs != [value] and all(_is_code(b, rel, flow, s, depth + 1) for s in srcs)
    if isinstance(value, (ast.Attribute, ast.Call, ast.Subscript)):
        return typed_code(b, rel, flow, value, lambda v: _is_code(b, rel, flow, v, depth + 1))
    return False


def _trimmed(value: ast.expr) -> bool:
    return ((isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice) and value.slice.upper is not None)
            or (isinstance(value, ast.Call) and last_name(value.func) in _TRIMMERS))


def _path(value: ast.expr) -> bool:
    """Путь до места по правилу `proto`: литералы без пробелов, имена, атрибуты, склейка, выбор, обрезка."""
    if isinstance(value, ast.IfExp):
        return _path(value.body) and _path(value.orelse)
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        return _path(value.left) and _path(value.right)
    if isinstance(value, ast.JoinedStr):
        return all(_path(v.value if isinstance(v, ast.FormattedValue) else v) for v in value.values)
    if isinstance(value, ast.Constant):
        return value.value is None or (isinstance(value.value, str) and not _phrase(value.value))
    if isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice):
        return isinstance(value.value, (ast.Name, ast.Attribute))
    return isinstance(value, (ast.Name, ast.Attribute)) or (isinstance(value, ast.Call)
                                                            and last_name(value.func) in _TRIMMERS)


def _text_marks(flow: Flow, key: str, value: ast.expr) -> set[str]:
    if key == "path" and _path(value):
        return set()
    trimmed = key in _SYSTEM_KEYS and _trimmed(value)
    marks = set()
    for expr in reach(flow, value):
        for n in ast.walk(expr):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and _phrase(n.value) and n.value.strip():
                marks.add(PHRASE)
            elif trimmed:
                continue                                     # обрезанный текст системы: судится только фраза в нём
            elif ((isinstance(n, ast.Call) and last_name(n.func) in _TEXT_CALLS)
                  or (isinstance(n, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) for v in n.values))
                  or (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod)
                      and isinstance(n.left, (ast.JoinedStr, ast.Constant)) and not isinstance(
                          getattr(n.left, "value", ""), (int, float)))
                  or (isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Slice)
                      and isinstance(n.value, (ast.Name, ast.Attribute, ast.Call, ast.Subscript)))):
                marks.add(TEXT)
    return marks


def _refusals(b: Builders, rel: str) -> list[tuple[ast.expr | None, list[ast.expr], list[ast.keyword]]]:
    """(выражение причины или `None`, выражения словарей данных, именованные данные) каждого отказа."""
    out = []
    for node in shape_of(b.trees, rel).calls:
        if last_name(node.func) in _ERRORS:
            data = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "data"),
                                                                 None)
            out.append((None, [data] if data is not None else [], []))
            continue
        fn = b.of(rel, node)
        if fn is None:
            continue
        pos = [p.arg for p in (*fn.args.posonlyargs, *fn.args.args)]
        shift = 1 if pos and pos[0] in ("self", "cls") and isinstance(node.func, ast.Attribute) else 0
        at = pos.index("why") - shift if "why" in pos else -1
        why = node.args[at] if 0 <= at < len(node.args) else next(
            (k.value for k in node.keywords if k.arg == "why"), None)
        named = set(Flow.params(fn))
        out.append((why, [k.value for k in node.keywords if k.arg is None],
                    [k for k in node.keywords if k.arg is not None and k.arg not in named]))
    return out


def refusal_data(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Значения данных отказа не по правилу в модулях агента и службы хоста."""
    b = Builders(trees)
    out = []
    for rel in trees:
        if not _in_scope(rel):
            continue
        refusals = _refusals(b, rel)
        if not refusals:
            continue
        flow = flow_of(trees, rel)
        found: dict[tuple[int, str], Place] = {}

        def judge(key: str, value: ast.expr) -> None:
            if key == "why":
                marks = set() if _is_code(b, rel, flow, value) else {NOT_CODE}
            elif isinstance(value, ast.Name) and typed_code(b, rel, flow, value, lambda v: False):
                marks = set()                                # имя объявлено `Literal` кодовых слов — не текст
            else:
                marks = _text_marks(flow, key, value)
            if marks:
                found.setdefault((id(value), key), Place(rel, value.lineno, f"{key}: {', '.join(sorted(marks))}"))

        for why, dicts, named in refusals:
            if why is not None:
                judge("why", why)
            for kw in named:
                judge(str(kw.arg), kw.value)
            for data in dicts:
                items, opaque = flow.parts(data)
                for key, value in items:
                    judge(key, value)
                for o in opaque:
                    if not _var_keyword(flow, o) and not (isinstance(o, ast.Attribute) and o.attr == "data"
                                                          and isinstance(o.value, ast.Call)
                                                          and last_name(o.value.func) == "invalid"):
                        found.setdefault((id(o), "*"), Place(rel, o.lineno, f"{WHOLE}: {ast.unparse(o)}"))
        out += found.values()
    return out


# ── двойники договора ───────────────────────────────────────────────────────

def twin_files(rels: Mapping[str, object]) -> set[str]:
    return {rel for rel in rels if _in_scope(rel) and "contract" in rel.rsplit("/", 1)[-1]}


def twin_phrases(texts: Mapping[str, str]) -> list[Place]:
    """Слова о повторе условий тела в файлах агента и службы хоста — и через перенос строки."""
    out = []
    for rel, text in texts.items():
        if not _in_scope(rel):
            continue
        flat, lines = "", []
        for no, line in enumerate(text.splitlines(), 1):
            bit = line.strip().lstrip("#").strip() + " "
            flat += bit
            lines += [no] * len(bit)
        out += [Place(rel, lines[m.start()], m.group(0).lower()) for m in _SAME.finditer(flat)]
    return out


def _product_texts() -> dict[str, str]:
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in product_trees() if _in_scope(rel)}


# ── потолки ─────────────────────────────────────────────────────────────────

def test_refusal_data_of_agent_and_host_service_without_codes_only_goes_down():
    places = refusal_data(product_trees())
    grown, slack = counted_list_problems(places, DATA_LIST)
    assert not grown, ("данные отказа в модуле агента или службы хоста — не кодом: причина — кодовое слово, текста в "
                       "данных нет (текст ошибки системы — только обрезанным под ключом os или tail):\n" + grown
                       + "\n  что найдено:\n  " + "\n  ".join(str(p) for p in places if p.file in grown))
    assert not slack, slack


def test_contract_twin_files_are_a_closed_list():
    found = twin_files(product_trees())
    new, gone = sorted(found - TWIN_FILES), sorted(TWIN_FILES - found)
    assert not new, ("новый слой, повторяющий условия тела рядом с договором, — отказ кодом даёт само тело:\n  "
                     + "\n  ".join(new))
    assert not gone, "двойника больше нет — сними строку перечня:\n  " + "\n  ".join(gone)


def test_words_about_repeating_the_body_in_the_same_order_only_go_down():
    grown, slack = counted_list_problems(twin_phrases(_product_texts()), TWINS_LIST)
    assert not grown, ("условия тела повторены «в том же порядке» в другом месте — новое условие придётся писать "
                       "дважды; пусть тело само отвечает кодом:\n" + grown)
    assert not slack, slack


# ── сторож видит подложенное ────────────────────────────────────────────────

def _lines(places: list[Place]) -> list[str]:
    return sorted(f"{p.file.rpartition('/')[2]}:{p.line} {p.what}" for p in places)


_OPS = (
    "from awgbot.proto.errors import ApiError, RemoteError, clip, invalid\n"
    "from awgbot.agent.x.model import BUSY, WORDY\n"
    "from awgbot.agent.x._refuse import failed as refuse\n"
    "LOCAL = 'no_slot'\n"
    "SAID = 'слот занят'\n"
    "def failed(why, **data):\n"
    "    return ApiError('failed', {'why': why, **data})\n"
    "def _again(why, slot):\n"
    "    return failed(why, slot=slot)\n"
    "def good(self, e, slot, ok, done):\n"                                          # 10
    "    raise ApiError('failed', {'why': 'busy', 'slot': slot, 'n': len(done), 'os': str(e)[:120]})\n"
    "    raise failed(BUSY, slot=int(slot), code=done.code, tail=tail(done.err or done.out))\n"
    "    raise failed(LOCAL if ok else 'gone', via=clip(e.via))\n"
    "    raise _again('busy', slot)\n"
    "    raise refuse(BUSY, slot=slot)\n"
    "    raise ApiError('invalid', {**invalid('$.x', 'type').data, 'min': 1})\n"
    "    raise ApiError('denied')\n"
    "    return {'ok': False, 'why': 'слова не в отказе', 'error': str(e)}\n"
    "def bad(self, e, slot, why, done, res):\n"
    "    raise ApiError('failed', {'why': 'слот занят'})\n"                         # 20
    "    raise ApiError('failed', {'why': f'slot_{slot}', 'detail': str(e)})\n"
    "    raise failed(SAID)\n"
    "    raise failed(WORDY, detail=f'не вышло: {e}')\n"
    "    raise failed(why)\n"
    "    raise failed(str(getattr(e, 'why', '') or BUSY), **{'detail': str(e)})\n"
    "    raise refuse(BUSY, via=str(e), said=res['error'][:1000], note='disk is full')\n"
    "    raise _again(e.why, slot)\n"
    "    data = {'why': BUSY}\n"
    "    data['detail'] = '%s: %s' % (slot, e)\n"
    "    data.update(os=str(e), tail=', '.join(done.lines))\n"                      # 30
    "    raise RemoteError('failed', data, via='core')\n"
    "    text = repr(e)\n"
    "    raise ApiError('failed', data={'why': BUSY, 'detail': text})\n"
    "    raise ApiError('failed', {**e.data, 'why': BUSY})\n"
    "    raise ApiError(e.name, dict(e.data))\n"
    "    raise failed(BUSY, **self.more())\n"
    "def caller(self, e):\n"
    "    bad(self, e, 1, str(e), None, None)\n"
    "    self.bad(e, 1, BUSY, None, None)\n")


def test_the_guard_sees_planted_refusal_data_without_codes_in_every_form():
    trees = planted(
        awgbot__agent__x__ops=_OPS,
        awgbot__agent__x__model="BUSY = 'busy'\nWORDY = 'идёт переключение'\n",
        awgbot__agent__x___refuse="from awgbot.proto.errors import ApiError\n"
                                  "def failed(why, **data):\n    return ApiError('failed', {'why': why, **data})\n",
        awgbot__core__y__ops="from awgbot.proto.errors import ApiError\n"
                             "def f(e, name):\n"
                             "    raise ApiError('failed', {'cmd': 'nft', 'why': 'spawn', 'os': str(e)})\n",
        awgbot__render__z="from awgbot.proto.errors import ApiError\n"
                          "def f(e):\n    raise ApiError('failed', {'why': 'не в агенте и не в службе хоста', 'detail': str(e)})\n")
    assert _lines(refusal_data(trees)) == sorted([
        f"ops.py:20 why: {NOT_CODE}", f"ops.py:21 why: {NOT_CODE}", f"ops.py:21 detail: {TEXT}",
        f"ops.py:22 why: {NOT_CODE}", f"ops.py:23 why: {NOT_CODE}", f"ops.py:23 detail: {TEXT}, {PHRASE}",
        f"ops.py:25 why: {NOT_CODE}", f"ops.py:25 detail: {TEXT}",
        f"ops.py:26 via: {TEXT}", f"ops.py:26 said: {TEXT}", f"ops.py:26 note: {PHRASE}",
        f"ops.py:27 why: {NOT_CODE}",
        f"ops.py:29 detail: {TEXT}, {PHRASE}", f"ops.py:30 os: {TEXT}", f"ops.py:30 tail: {TEXT}, {PHRASE}",
        f"ops.py:33 detail: {TEXT}", f"ops.py:34 {WHOLE}: e.data", f"ops.py:35 {WHOLE}: e.data",
        f"ops.py:36 {WHOLE}: self.more()",
        f"ops.py:38 why: {NOT_CODE}",                        # параметр `why` функции с отказом судится у вызова
        f"ops.py:3 os: {TEXT}"])


def test_code_words_numbers_and_trimmed_system_text_are_not_places():
    trees = planted(awgbot__agent__x__ops=_OPS.split("def bad(")[0],
                    awgbot__agent__x__model="BUSY = 'busy'\nWORDY = 'идёт переключение'\n",
                    awgbot__agent__x___refuse="from awgbot.proto.errors import ApiError\n"
                                              "def failed(why, **data):\n"
                                              "    return ApiError('failed', {'why': why, **data})\n")
    assert refusal_data(trees) == []


def test_the_refusal_list_tells_a_new_text_from_a_removed_one(tmp_path, monkeypatch):
    """Новый текст в данных отказа — рост с файлом и строкой; текст заменён кодом — «опусти»."""
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("awgbot/agent/x/ops.py 1\n", encoding="utf-8")
    one = "def f(e):\n    raise ApiError('failed', {'why': 'io', 'detail': str(e)})\n"
    assert counted_list_problems(refusal_data(planted(awgbot__agent__x__ops=one)), path) == ("", "")
    two = one + "def g(e):\n    raise ApiError('failed', {'why': 'нет связи'})\n"
    grown, _ = counted_list_problems(refusal_data(planted(awgbot__agent__x__ops=two)), path)
    assert grown == "  awgbot/agent/x/ops.py: стало 2 при потолке 1 — новое место среди строк 2, 4"
    none = "def f(e):\n    raise ApiError('failed', {'why': 'io', 'os': str(e)[:120]})\n"
    _, slack = counted_list_problems(refusal_data(planted(awgbot__agent__x__ops=none)), path)
    assert slack == "  awgbot/agent/x/ops.py: больше не находится — сними строку из list.txt"


def test_the_guard_sees_a_new_contract_twin_file_and_words_about_repeating_the_body():
    rels = dict.fromkeys(["awgbot/agent/x/_contract.py", "awgbot/agent/x/contract_codes.py", "awgbot/core/y/ops.py",
                          "awgbot/agent/x/ops.py", "awgbot/render/z/_contract.py"])
    assert twin_files(rels) == {"awgbot/agent/x/_contract.py", "awgbot/agent/x/contract_codes.py"}
    texts = {
        "awgbot/agent/x/_codes.py": '"""Условия проверяются до тела в том же\nпорядке и теми же шагами, что у тела."""\n'
                                    "def blocked(m):\n"
                                    "    # те же условия и тот же\n    # порядок, что у слов тела\n"
                                    "    return None\n",
        "awgbot/core/y/model.py": "class Routes:\n    subnets: tuple  # по подсетям запроса, в том же порядке\n",
        "awgbot/core/y/ops.py": "def ready():\n    # Теми же проверками, что делает подготовка.\n    return 1\n",
        "awgbot/render/z.py": "# в том же порядке, что у тела\n",
    }
    assert sorted(str(p) for p in twin_phrases(texts)) == [
        "awgbot/agent/x/_codes.py:1 в том же порядке", "awgbot/agent/x/_codes.py:2 теми же шагами",
        "awgbot/agent/x/_codes.py:4 те же условия", "awgbot/agent/x/_codes.py:4 тот же порядок",
        "awgbot/core/y/ops.py:2 теми же проверками"]


def test_the_twin_list_tells_new_words_from_removed_ones(tmp_path, monkeypatch):
    """Новые слова о повторе тела — рост с файлом и строкой; повтор снят — «сними строку»."""
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("awgbot/agent/x/_codes.py 1\n", encoding="utf-8")
    one = "def blocked(m):\n    # те же условия, что у слов тела\n    return None\n"
    assert counted_list_problems(twin_phrases({"awgbot/agent/x/_codes.py": one}), path) == ("", "")
    more = one + "def ready(m):\n    # в том же порядке, что делает подготовка\n    return None\n"
    assert counted_list_problems(twin_phrases({"awgbot/agent/x/_codes.py": more}), path) == (
        "  awgbot/agent/x/_codes.py: стало 2 при потолке 1 — новое место среди строк 2, 5", "")
    assert counted_list_problems(twin_phrases({"awgbot/agent/x/_codes.py": "def blocked(m):\n    return None\n"}),
                                 path) == ("", "  awgbot/agent/x/_codes.py: больше не находится — сними строку из list.txt")


def test_the_walk_sees_the_refusals_of_the_agent_and_the_host_service():
    """Сторож не зелёный по пустоте: файлов агента и службы хоста — сотни, отказов в них — сотни."""
    trees = product_trees()
    scope = [rel for rel in trees if _in_scope(rel)]
    assert len(scope) >= 500, f"файлов в обходе {len(scope)} — сторож смотрит не туда"
    b = Builders(trees)
    assert sum(len(_refusals(b, rel)) for rel in scope) >= 300
    assert len(_product_texts()) == len(scope)
