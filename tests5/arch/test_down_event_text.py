"""Сторожа-потолки: место выпуска события не кладёт в поля текст — причина едет кодом, слова
собирает тот, кто показывает.

Событие читают все интерфейсы и журнал; его поля — факты. Счета по `awgbot/**` без `render`,
`proto` и службы хоста (там событий не выпускают):

- место выпуска события, которое кладёт в поле текст, — перечень «файл число»
  `down_event_text_emits.txt` рядом. Выпуск — вызов `.emit(…)`, передача его на исполнение
  (`to_thread(x.emit, …)`, `partial`), вызов под другим именем (`send = x.emit`,
  `getattr(x, "emit")`, импорт имени). Поля разбираются там, где собраны: литералом, именем с
  записями по ключу и `update`, функцией того же файла, параметром (по вызовам в файле),
  вливанием `**`. Значение (и то, что присвоено именам в нём) — текст, когда в нём: текст
  исключения (`str(e)`, `repr`, f-строка, `%`, `e.args`, `e.stderr`); текст ошибки под именем
  (`str(…)` и f-строка над `error`, `err`, `tail`, `stderr`, `detail`); литерал с кириллицей;
  имя из пакета слов (`awgbot.render`, модули `texts` и `words`; пояс и разбор времени из
  `render` — не слова); и поле причины, наполненное не кодом (не литерал-слово, не константа,
  не выбор из них), когда тип поля в каталоге — не код причины или событие названо
  переменной. У поля типа «текст ошибки системы» текст исключения, текст ошибки и причина не
  кодом — не нарушение; фраза и слова — нарушение и там;
- выпуски, поля которых собраны не в этом файле (словарь из чужой функции, из таблицы по
  ключу), — числом: там сторож значений не видит.

Событие узнаётся по имени `evt_…`, за выбором `a if … else b` (оба — события) и за псевдонимом
модуля событий `Имя: Final = evt_…`. Запись события (класс с полями `kind`, `variant`, `fields`)
судится там, где построена, как выпуск; выпуск готовой записи `emit(e.kind, e.variant, e.fields)`
невидимым не считается — её поля уже судились на постройке.

Поля каталога судит `test_down_event_catalog.py`.

Вне сторожа: текст, пришедший значением из другого файла под именем без признаков (параметр
функции, которую зовут снаружи; поле объекта) — кроме поля причины, которое судится по типу
каталога; поле с текстом, названное не как причина (`note`, `info`) и наполненное так же;
выпуск по трём полям одного объекта, который записью события не строился.

Цена ошибки: причина срыва переезда или отказа шлюза уходит во второй интерфейс и в письмо
русской фразой и текстом исключения с путями хоста. Всё только убывает.
"""
from __future__ import annotations

import ast
import functools
import re
from pathlib import Path
from typing import Callable, Final, Mapping

from tests5.kit.arch import (CYRILLIC, Flow, Place, _relative, class_home, counted_list_problems, evcatalog, flow_of,
                             last_name, planted, product_trees, reach, shape_of)
from tests5.kit.arch.evcatalog import CODE_TYPE, SYSTEM_TEXT_TYPE, Catalog, base_type, names_a_reason, product_catalog

EMITS_LIST = Path(__file__).resolve().parent / "down_event_text_emits.txt"
UNSEEN_FIELDS = 0                                      # выпусков с полями, собранными вне файла, — только вниз

_WORD = re.compile(r"[a-z0-9_]*")
_EXC_NAMES = frozenset({"e", "ex", "exc", "err", "error"})
_EXC_ATTRS = frozenset({"args", "stderr", "stdout", "output", "strerror", "msg", "message", "reason"})
_ERR_NAMES = frozenset({"err", "stderr", "stdout", "tail", "detail", "traceback"})
_TEXT_CALLS = frozenset({"str", "repr", "format", "join", "format_exc", "format_exception"})
# пакеты слов: всё, что оттуда взято, — слова для человека; пояс и разбор времени — нет
_WORDS = ("awgbot.render",)
_NOT_WORDS = ("awgbot.render.timeutil", "awgbot.render.moment")
_WORDS_TAILS = frozenset({"texts", "_texts", "words", "_words"})
_BY_NAME = frozenset({"getattr", "attrgetter", "methodcaller"})
# выпуск под своим именем (`from … import emit`) берут только из очереди событий ядра: одноимённая
# функция модуля (сборщик действий автомата, отправка в сессию) — другая подпись, не выпуск
_QUEUE = "awgbot.agent.kernel.events"
# здесь событий не выпускают
_NOT_EMITTERS = ("awgbot/render/", "awgbot/proto/", "awgbot/core/")

EXC, ERR, PHRASE, WORDS, NOT_CODE = "текст исключения", "текст ошибки", "фраза", "слова", "причина не кодом"
_SYSTEM = frozenset({EXC, ERR, NOT_CODE})


# ── места выпуска ───────────────────────────────────────────────────────────

def _is_emit(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "emit"


def _emit_by_name(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and last_name(node.func) in _BY_NAME
            and any(isinstance(a, ast.Constant) and a.value == "emit" for a in node.args))


def _emit_names(rel: str, tree: ast.Module) -> set[str]:
    """Имена, под которыми в файле живёт выпуск: `send = x.emit`, `getattr(x, "emit")`, импорт из очереди."""
    pkg = ".".join(rel.split("/")[:-1])
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and (_is_emit(node.value) or _emit_by_name(node.value)):
            out |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.ImportFrom):
            head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
            if head == _QUEUE or head.startswith(_QUEUE + "."):
                out |= {a.asname or a.name for a in node.names if a.name == "emit"}
    return out


def _module_names(trees: Mapping[str, ast.Module], rel: str) -> set[str]:
    """Имена файла, связанные импортом с модулем дерева: `x.emit` над ними — функция модуля, не очередь."""
    home = class_home(trees)
    out = set()
    for name, b in home.names(rel).items():
        if b[0] == "module" or (b[0] == "from" and home.file_of(f"{b[1]}.{b[2]}") is not None):
            out.add(name)
    return out


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def emits(trees: Mapping[str, ast.Module], rel: str) -> list[tuple[ast.Call, ast.expr | None, ast.expr | None]]:
    """(вызов, выражение имени события, выражение полей) каждого выпуска в файле."""
    names, modules = _emit_names(rel, trees[rel]), _module_names(trees, rel)
    out = []
    for node in shape_of(trees, rel).calls:
        f = node.func
        if _is_emit(f) and isinstance(f.value, ast.Name) and f.value.id in modules:
            continue
        if _is_emit(f) or _emit_by_name(f) or (isinstance(f, ast.Name) and f.id in names):
            args = node.args
        else:
            at = next((i for i, a in enumerate(node.args)
                       if _is_emit(a) or _emit_by_name(a) or (isinstance(a, ast.Name) and a.id in names)), None)
            if at is None:
                continue
            args = node.args[at + 1:]
        out.append((node, args[0] if args else _kw(node, "kind"), args[2] if len(args) > 2 else _kw(node, "fields")))
    return out


_RECORD: Final = frozenset({"kind", "variant", "fields"})


def records(trees: Mapping[str, ast.Module], rel: str) -> list[tuple[ast.Call, ast.expr | None, ast.expr | None]]:
    """(вызов, выражение имени события, выражение полей) каждой постройки записи события в файле."""
    home = class_home(trees)
    out = []
    for node in shape_of(trees, rel).calls:
        if not isinstance(node.func, (ast.Name, ast.Attribute)) or not last_name(node.func)[:1].isupper():
            continue
        place = home.of(rel, node.func)
        cls = None if place is None else next((n for n in trees[place.file].body if isinstance(n, ast.ClassDef)
                                              and n.lineno == place.line), None)
        own = {st.target.id for st in cls.body if isinstance(st, ast.AnnAssign)
               and isinstance(st.target, ast.Name)} if cls is not None else set()
        if _RECORD <= own:
            args = node.args
            out.append((node, args[0] if args else _kw(node, "kind"), args[2] if len(args) > 2 else _kw(node, "fields")))
    return out


def _passes_a_record(kind: ast.expr | None, fields: ast.expr | None) -> bool:
    """Выпуск готовой записи: имя события и поля — атрибуты `kind` и `fields` одного имени."""
    return (isinstance(kind, ast.Attribute) and kind.attr == "kind" and isinstance(kind.value, ast.Name)
            and isinstance(fields, ast.Attribute) and fields.attr == "fields" and isinstance(fields.value, ast.Name)
            and kind.value.id == fields.value.id)


def _alias(trees: Mapping[str, ast.Module], rel: str, src: ast.expr) -> str:
    """Имя события за псевдонимом модуля событий `Имя: Final = evt_…` (`ev.FAILED` или `FAILED` импортом);
    не такой псевдоним — пусто."""
    home = class_home(trees)
    b = home.names(rel).get(src.value.id if isinstance(src, ast.Attribute) and isinstance(src.value, ast.Name)
                            else src.id if isinstance(src, ast.Name) else "")
    if b is None or b[0] not in ("module", "from") or (isinstance(src, ast.Name) and b[0] != "from"):
        return ""
    if isinstance(src, ast.Attribute):
        mod, name = (b[1] if b[0] == "module" else f"{b[1]}.{b[2]}"), src.attr
    else:
        mod, name = b[1], b[2]
    f = home.file_of(mod)
    for st in trees[f].body if f is not None else []:
        if (isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.target.id == name
                and isinstance(st.annotation, ast.Name) and st.annotation.id == "Final"
                and isinstance(st.value, (ast.Name, ast.Attribute))):
            got = last_name(st.value)
            return got if got.startswith("evt_") else ""
    return ""


def _kinds(flow: Flow, expr: ast.expr | None, alias: Callable[[ast.expr], str] = lambda _src: "") -> set[str]:
    """Имена событий, которыми может быть выражение; не видно — пусто."""
    if expr is None:
        return set()
    out = set()
    for src in flow.sources(expr):
        if isinstance(src, ast.IfExp):
            body, orelse = _kinds(flow, src.body, alias), _kinds(flow, src.orelse, alias)
            if not body or not orelse:
                return set()
            out |= body | orelse
            continue
        name = src.value if isinstance(src, ast.Constant) and isinstance(src.value, str) else last_name(src)
        if not name.startswith("evt_"):
            name = alias(src)
        if not name.startswith("evt_"):
            return set()
        out.add(name)
    return out


def _types(catalog: Catalog, kinds: set[str], key: str) -> set[str] | None:
    found = {base_type(fields[key]) for kind in kinds for fields in catalog.get(kind, {}).values() if key in fields}
    return None if kinds and not found and all(k in catalog for k in kinds) else found


def _word_names(rel: str, tree: ast.Module) -> set[str]:
    """Имена файла, взятые из пакетов слов."""
    pkg = ".".join(rel.split("/")[:-1])

    def words(target: str) -> bool:
        if target.startswith(_NOT_WORDS):
            return False
        return target.startswith(_WORDS) or bool(_WORDS_TAILS & set(target.split(".")))

    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            head = _relative(pkg, node.level, node.module) if node.level else (node.module or "")
            out |= {a.asname or a.name for a in node.names if words(f"{head}.{a.name}")}
        elif isinstance(node, ast.Import):
            out |= {a.asname or a.name.split(".")[0] for a in node.names if words(a.name)}
    return out


def _exc_names(tree: ast.Module) -> frozenset[str]:
    return _EXC_NAMES | {n.name for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.name}


def _error_name(name: str) -> bool:
    low = name.lower()
    return low in _ERR_NAMES or "error" in low or "_err" in low or low.startswith("err_")


def _looks_like_error(node: ast.AST) -> bool:
    for n in ast.walk(node):
        name = n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else last_name(n) \
            if isinstance(n, (ast.Name, ast.Attribute)) else ""
        if name.isidentifier() and _error_name(name):
            return True
    return False


def _text_makers(node: ast.AST) -> list[ast.AST]:
    """Узлы, которые делают строку из чего угодно: `str(…)`, `repr`, `.format`, `.join`, f-строка, `%`."""
    return [n for n in ast.walk(node)
            if (isinstance(n, ast.Call) and last_name(n.func) in _TEXT_CALLS)
            or (isinstance(n, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) for v in n.values))
            or (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod) and isinstance(n.left, (ast.Constant, ast.JoinedStr))
                and isinstance(getattr(n.left, "value", None), (str, list)))]


def _is_code(flow: Flow, value: ast.expr, depth: int = 0) -> bool:
    """Значение статически — кодовое слово: литерал, выбор из литералов, константа."""
    if isinstance(value, ast.Constant):
        return isinstance(value.value, str) and _WORD.fullmatch(value.value) is not None
    if isinstance(value, ast.IfExp):
        return _is_code(flow, value.body, depth) and _is_code(flow, value.orelse, depth)
    if isinstance(value, ast.BoolOp):
        return all(_is_code(flow, v, depth) for v in value.values)
    if isinstance(value, ast.Name) and depth < 3:
        srcs = flow.sources(value)
        if srcs == [value]:
            return value.id.isupper()                    # константа, пришедшая импортом
        return all(_is_code(flow, s, depth + 1) for s in srcs)
    return isinstance(value, ast.Attribute) and value.attr.isupper()


def text_marks(flow: Flow, key: str, value: ast.expr, types: set[str] | None, excs: frozenset[str],
               words: set[str]) -> set[str]:
    """Чем значение поля — текст (пусто — не текст). `types` — типы поля по каталогу: пусто —
    какое событие, не видно; `None` — событие видно, и такого поля у него нет (словарь общий
    для нескольких событий: поле судится у того, которое его несёт)."""
    marks: set[str] = set()
    for expr in reach(flow, value):
        for n in ast.walk(expr):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and CYRILLIC.search(n.value):
                marks.add(PHRASE)
            elif isinstance(n, ast.Name) and n.id in words:
                marks.add(WORDS)
            elif isinstance(n, ast.Attribute) and n.attr in _EXC_ATTRS and last_name(n.value) in excs:
                marks.add(EXC)
        for maker in _text_makers(expr):
            if any(isinstance(n, ast.Name) and n.id in excs for n in ast.walk(maker)):
                marks.add(EXC)
            elif _looks_like_error(maker):
                marks.add(ERR)
    if names_a_reason(key) and types not in ({CODE_TYPE}, None) and not _is_code(flow, value):
        marks.add(NOT_CODE)
    return marks - _SYSTEM if types == {SYSTEM_TEXT_TYPE} else marks


@functools.lru_cache(maxsize=1)
def product_emits() -> tuple[list[Place], list[Place]]:
    return text_emits(product_trees(), product_catalog())


def _emitters(trees: Mapping[str, ast.Module]) -> list[str]:
    return [rel for rel in trees if not rel.startswith(_NOT_EMITTERS)
            and ("emit" in (words := shape_of(trees, rel).words) or any(w.startswith("evt_") for w in words))]


def text_emits(trees: Mapping[str, ast.Module], catalog: Catalog) -> tuple[list[Place], list[Place]]:
    """(поля событий с текстом, выпуски с полями, собранными вне файла)."""
    texts: list[Place] = []
    unseen: list[Place] = []
    for rel in _emitters(trees):
        tree = trees[rel]
        flow, excs, words = flow_of(trees, rel), _exc_names(tree), _word_names(rel, tree)
        found: dict[tuple[int, str], tuple[int, set[str], set[str]]] = {}     # одно значение — одно место
        for call, kind, fields in emits(trees, rel) + records(trees, rel):
            if _passes_a_record(kind, fields):
                continue
            kinds = _kinds(flow, kind, functools.partial(_alias, trees, rel))
            items, opaque = flow.parts(fields)
            if opaque:
                unseen.append(Place(rel, call.lineno, ", ".join(sorted({ast.unparse(o) for o in opaque}))))
            for key, value in items:
                marks = text_marks(flow, key, value, _types(catalog, kinds, key), excs, words)
                if marks:
                    _, of, got = found.setdefault((id(value), key), (value.lineno, set(), set()))
                    of |= kinds
                    got |= marks
        texts += [Place(rel, line, f"{'|'.join(sorted(of)) or '?'} {key}: {', '.join(sorted(got))}")
                  for (_, key), (line, of, got) in found.items()]
    return texts, unseen


# ── потолки ─────────────────────────────────────────────────────────────────

def test_emit_sites_putting_text_into_event_fields_only_go_down():
    texts, _ = product_emits()
    grown, slack = counted_list_problems(texts, EMITS_LIST)
    assert not grown, ("в поле события кладётся текст — событие несёт факты и код причины, слова собирает "
                       "шаблон того, кто показывает:\n" + grown + "\n  что найдено:\n  "
                       + "\n  ".join(str(p) for p in texts if p.file in grown))
    assert not slack, slack


def test_emits_with_fields_built_out_of_sight_only_go_down():
    _, unseen = product_emits()
    assert len(unseen) <= UNSEEN_FIELDS, (f"поля события собраны не в файле выпуска — стало {len(unseen)} при потолке "
                                          f"{UNSEEN_FIELDS}; собери словарь полей рядом с выпуском:\n  "
                                          + "\n  ".join(map(str, unseen)))
    assert len(unseen) == UNSEEN_FIELDS, f"стало меньше — опусти потолок до {len(unseen)} (записано {UNSEEN_FIELDS})"


def test_the_walk_sees_the_emit_sites_of_the_agent():
    """Сторож не зелёный по пустоте: файлов, выпускающих события, в агенте — сотни."""
    trees = product_trees()
    files = _emitters(trees)
    assert len(files) >= 50, f"файлов с выпуском событий найдено {len(files)} — сторож смотрит не туда"
    assert sum(len(emits(trees, rel)) for rel in files) >= 120


# ── сторож видит подложенное ────────────────────────────────────────────────

def _lines(places: list[Place]) -> list[str]:
    return sorted(f"{p.file.rpartition('/')[2]}:{p.line} {p.what}" for p in places)


def test_the_guard_sees_planted_text_in_event_fields_in_every_form_of_emit():
    trees = planted(
        awgbot__agent__x__a="import asyncio\nfrom functools import partial\n"
                            "from awgbot.proto import events as ev\n"
                            "from awgbot.render import gateway as words\n"
                            "from awgbot.render.timeutil import now_iso\n"
                            "def direct(self, slot):\n"
                            "    try:\n        apply()\n"
                            "    except OSError as boom:\n"
                            "        self.events.emit(ev.evt_gateway_apply_failed, 'refused',\n"
                            "                         {'slot': slot, 'reason': str(boom), 'note': now_iso()})\n"
                            "def named(self, slot, res, e):\n"
                            "    fields = {'slot': slot}\n"
                            "    fields['reason'] = f'скрипт отказал: {e}'\n"
                            "    fields.update(note=str(res.get('error') or ''))\n"
                            "    fields |= {'back_why': res['back_why']}\n"
                            "    self.events.emit(ev.evt_gateway_apply_failed, 'refused', fields)\n"
                            "def _fields(slot, why):\n"
                            "    return {'slot': slot, 'reason': why, 'note': words.apply_note(slot)}\n"
                            "def by_function(self, slot):\n"
                            "    self.events.emit(ev.evt_gateway_apply_failed, 'refused', _fields(slot, 'шлюз занят'))\n"
                            "def _say(events, kind, fields):\n"
                            "    events.emit(kind, '', fields)\n"
                            "def by_parameter(self, e):\n"
                            "    _say(self.events, ev.evt_gateway_apply_failed, {'reason': repr(e), 'note': 'x'})\n"
                            "async def handed_over(self, e, out):\n"
                            "    await asyncio.to_thread(self.events.emit, ev.evt_gateway_apply_failed, 'crashed',\n"
                            "                            {'error': [str(x) for x in e.args], 'cause': 'io'})\n"
                            "    later = partial(self.events.emit, ev.evt_gateway_apply_failed, 'refused',\n"
                            "                    {'reason': '%s' % e})\n"
                            "    send = self.events.emit\n"
                            "    send(ev.evt_gateway_apply_failed, 'refused', {'reason': e.stderr})\n"
                            "    getattr(self.events, 'emit')(ev.evt_gateway_apply_failed, 'refused',\n"
                            "                                 {'note': 'tail: ' + str(out.tail)})\n"
                            "    said = [lambda f={'reason': 'нет связи'}: self.events.emit(ev.evt_gateway_apply_failed, '', f)]\n"
                            "    return later, said\n"
                            "def spread(self, base, why):\n"
                            "    more = {'note': words.NOTE}\n"
                            "    self.events.emit(ev.evt_gateway_apply_failed, 'refused', {**base, **more, 'reason': why})\n",
        awgbot__agent__y__b="from awgbot.agent.kernel.events.queue import emit\n"
                            "def tick(ev, e):\n"
                            "    emit(ev.evt_gateway_apply_failed, 'refused', {'reason': str(e)})\n",
        awgbot__render__c="def f(self, ev, e):\n    self.events.emit(ev.evt_gateway_apply_failed, '', {'reason': str(e)})\n")
    texts, unseen = text_emits(trees, evcatalog.catalog_of(evcatalog.SAMPLE))
    assert _lines(texts) == sorted([
        f"a.py:11 evt_gateway_apply_failed reason: {NOT_CODE}, {EXC}",
        f"a.py:14 evt_gateway_apply_failed reason: {NOT_CODE}, {EXC}, {PHRASE}",
        f"a.py:15 evt_gateway_apply_failed note: {ERR}",
        f"a.py:16 evt_gateway_apply_failed back_why: {NOT_CODE}",
        f"a.py:19 evt_gateway_apply_failed reason: {NOT_CODE}, {PHRASE}",
        f"a.py:19 evt_gateway_apply_failed note: {WORDS}",
        f"a.py:25 evt_gateway_apply_failed reason: {NOT_CODE}, {EXC}",
        f"a.py:28 evt_gateway_apply_failed error: {NOT_CODE}, {EXC}",
        f"a.py:30 evt_gateway_apply_failed reason: {NOT_CODE}, {EXC}",
        f"a.py:32 evt_gateway_apply_failed reason: {NOT_CODE}, {EXC}",
        f"a.py:34 evt_gateway_apply_failed note: {ERR}",
        f"a.py:35 evt_gateway_apply_failed reason: {NOT_CODE}, {PHRASE}",
        f"a.py:38 evt_gateway_apply_failed note: {WORDS}",
        f"a.py:39 evt_gateway_apply_failed reason: {NOT_CODE}",
        f"b.py:3 evt_gateway_apply_failed reason: {NOT_CODE}, {EXC}"])
    assert _lines(unseen) == ["a.py:39 base"], "влитый словарь-параметр без вызовов в файле — поля не видны"


def test_codes_facts_and_system_text_fields_are_not_text():
    trees = planted(
        awgbot__agent__x__a="from awgbot.proto import events as ev\n"
                            "from awgbot.agent.x.model import BUSY\n"
                            "from awgbot.render.timeutil import now_iso\n"
                            "LOCAL = 'no_link'\n"
                            "def f(self, slot, e, done, res, why, ok):\n"
                            "    self.events.emit(ev.evt_gateway_apply_done, '', {'reason': why, 'skipped': list(res)})\n"
                            "    self.events.emit(ev.evt_gateway_apply_failed, 'refused',\n"
                            "                     {'slot': {'id': int(slot), 'name': str(slot.name)}, 'note': str(done.code),\n"
                            "                      'reason': 'busy' if ok else LOCAL, 'back_why': BUSY})\n"
                            "    self.events.emit(ev.evt_gateway_script_failed, '',\n"
                            "                     {'reason': 'script', 'detail': str(e), 'tail': str(res.get('error'))[:300]})\n"
                            "    self.log.emit('строка журнала: %s', str(e))\n"
                            "    self.events.emit(ev.evt_gateway_apply_failed, 'crashed', {'at': now_iso(), 'cause': why})\n")
    assert text_emits(trees, evcatalog.catalog_of(evcatalog.SAMPLE)) == ([], [])


def test_a_phrase_or_words_in_a_system_text_field_is_still_text():
    """Тип текста ошибки системы пропускает вывод системы, а не фразу для человека."""
    trees = planted(
        awgbot__agent__x__a="from awgbot.proto import events as ev\nfrom awgbot.render import gateway as words\n"
                            "def f(self, e):\n"
                            "    self.events.emit(ev.evt_gateway_script_failed, '',\n"
                            "                     {'reason': 'script', 'detail': f'скрипт отказал: {e}',\n"
                            "                      'tail': words.tail_of(e)})\n")
    texts, _ = text_emits(trees, evcatalog.catalog_of(evcatalog.SAMPLE))
    assert _lines(texts) == [f"a.py:5 evt_gateway_script_failed detail: {PHRASE}",
                             f"a.py:6 evt_gateway_script_failed tail: {WORDS}"]


def test_a_reason_of_an_event_the_guard_cannot_name_is_judged_as_not_a_code():
    """Имя события пришло переменной — тип поля не узнать: причина не литералом считается текстом."""
    trees = planted(awgbot__agent__z__a="def f(events, kind, why):\n    events.emit(kind, '', {'reason': why, 'cause': 'io'})\n")
    texts, _ = text_emits(trees, evcatalog.catalog_of(evcatalog.SAMPLE))
    assert _lines(texts) == [f"a.py:2 ? reason: {NOT_CODE}"]


def test_fields_built_in_another_file_are_reported_as_unseen():
    trees = planted(awgbot__agent__x__a="from awgbot.proto import events as ev\nfrom awgbot.agent.x._say import fields_of\n"
                                        "def f(self, slot):\n"
                                        "    self.events.emit(ev.evt_gateway_apply_done, '', fields_of(slot))\n"
                                        "    self.events.emit(ev.evt_gateway_apply_done, '', self.table[slot])\n"
                                        "    self.events.emit(ev.evt_gateway_apply_done)\n")
    texts, unseen = text_emits(trees, evcatalog.catalog_of(evcatalog.SAMPLE))
    assert texts == [] and _lines(unseen) == ["a.py:4 fields_of(slot)", "a.py:5 self.table[slot]"]


def test_a_function_of_a_module_named_emit_is_not_an_emit():
    """Одноимённая функция модуля (другая подпись) — не выпуск: ни импортом, ни через имя модуля."""
    trees = planted(awgbot__agent__x___rec="def emit(ctx, kind, variant, rec):\n    return ctx\n",
                    awgbot__agent__x__a="from awgbot.agent.x import _rec\nfrom awgbot.agent.x._rec import emit\n"
                                        "def f(ctx, rec, e):\n    _rec.emit(ctx, 'evt_gateway_apply_done', '', rec)\n"
                                        "    emit(ctx, 'evt_gateway_apply_done', str(e), rec)\n")
    assert emits(trees, "awgbot/agent/x/a.py") == []


def test_the_emit_list_tells_a_new_text_from_a_removed_one(tmp_path, monkeypatch):
    """Новый текст в поле события — рост с файлом и строкой; поле переведено на код — «опусти»,
    файл без текста — «сними строку»."""
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("awgbot/agent/x/a.py 2\n", encoding="utf-8")
    head = "from awgbot.proto import events as ev\ndef f(self, e, why):\n"
    two = head + ("    self.events.emit(ev.evt_gateway_apply_failed, 'refused', {'reason': str(e)})\n"
                  "    self.events.emit(ev.evt_gateway_apply_failed, 'refused', {'note': 'шлюз занят'})\n")
    catalog = evcatalog.catalog_of(evcatalog.SAMPLE)

    def problems(src: str) -> tuple[str, str]:
        return counted_list_problems(text_emits(planted(awgbot__agent__x__a=src), catalog)[0], path)

    assert problems(two) == ("", "")
    more = two + "    self.events.emit(ev.evt_gateway_apply_failed, 'refused', {'reason': f'{e}'})\n"
    assert problems(more) == ("  awgbot/agent/x/a.py: стало 3 при потолке 2 — новое место среди строк 3, 4, 5", "")
    less = two.replace("{'reason': str(e)}", "{'reason': 'busy'}")
    assert problems(less) == ("", "  awgbot/agent/x/a.py: стало меньше — опусти потолок до 1 (записано 2) в list.txt")
    none = head + "    self.events.emit(ev.evt_gateway_apply_done, '', {'reason': why})\n"
    assert problems(none) == ("", "  awgbot/agent/x/a.py: больше не находится — сними строку из list.txt")


def test_an_event_behind_a_final_alias_or_a_choice_of_events_is_judged_by_the_catalog():
    """Псевдоним `Final` и выбор из двух событий — поле судится по типу каталога; псевдоним без `Final`
    и выбор с переменной — событие не узнано, причина не кодом остаётся находкой."""
    trees = planted(
        awgbot__agent__x__events="from typing import Final\n"
                                 "from awgbot.proto.events import evt_gateway_apply_done, evt_gateway_apply_failed\n"
                                 "DONE: Final = evt_gateway_apply_done\nFAILED: Final = evt_gateway_apply_failed\n"
                                 "LOOSE = evt_gateway_apply_done\n",
        awgbot__agent__x__a="from awgbot.agent.x import events as ev\nfrom awgbot.agent.x.events import DONE, LOOSE\n"
                            "from awgbot.proto import events as pe\n"
                            "def f(self, cmd, whole):\n"
                            "    self.events.emit(ev.DONE, '', {'reason': str(cmd['reason'])})\n"
                            "    self.events.emit(DONE, '', {'reason': cmd['reason']})\n"
                            "    self.events.emit(pe.evt_gateway_apply_done if whole else pe.evt_gateway_apply_done, '',\n"
                            "                     {'reason': cmd['why']})\n"
                            "    self.events.emit(ev.FAILED, '', {'reason': str(cmd['reason'])})\n"
                            "    self.events.emit(LOOSE, '', {'reason': cmd['reason']})\n"
                            "    self.events.emit(pe.evt_gateway_apply_done if whole else cmd['kind'], '', {'reason': cmd['x']})\n"
                            "    self.events.emit(ev.DONE, '', {'reason': 'ok', 'label': f'скрипт: {cmd}'})\n")
    texts, unseen = text_emits(trees, evcatalog.catalog_of(evcatalog.SAMPLE))
    assert _lines(texts) == sorted([f"a.py:9 evt_gateway_apply_failed reason: {NOT_CODE}",
                                    f"a.py:10 ? reason: {NOT_CODE}",
                                    f"a.py:11 ? reason: {NOT_CODE}",
                                    f"a.py:12 evt_gateway_apply_done label: {PHRASE}"])
    assert unseen == []


def test_an_event_record_is_judged_where_it_is_built_and_its_emit_is_not_unseen():
    """Запись события (поля `kind`, `variant`, `fields`) судится на постройке в своём файле; выпуск готовой
    записи невидимым не считается; выпуск с полями другого объекта и постройка не записи — как прежде."""
    trees = planted(
        awgbot__agent__x__common="from dataclasses import dataclass\n"
                                 "@dataclass(frozen=True)\nclass Emit:\n    kind: str\n    variant: str\n    fields: dict\n"
                                 "@dataclass(frozen=True)\nclass Rule:\n    kind: str\n    note: str\n    data: dict\n",
        awgbot__agent__x__build="from awgbot.proto import events as ev\nfrom awgbot.agent.x.common import Emit, Rule\n"
                                "def progress(e):\n"
                                "    fields = {'reason': str(e)}\n"
                                "    return Emit(ev.evt_gateway_apply_failed, 'refused', fields)\n"
                                "def done(e):\n"
                                "    return [Emit(ev.evt_gateway_apply_done, '', {'reason': 'ok'}),\n"
                                "            Rule(ev.evt_gateway_apply_failed, 'x', {'reason': str(e)})]\n",
        awgbot__agent__x__tick="def process(c, out, other):\n"
                               "    for e in out.emits:\n"
                               "        c.events.emit(e.kind, e.variant, e.fields)\n"
                               "    for e in out.emits:\n"
                               "        c.events.emit(e.kind, e.variant, other.fields)\n")
    texts, unseen = text_emits(trees, evcatalog.catalog_of(evcatalog.SAMPLE))
    assert _lines(texts) == [f"build.py:4 evt_gateway_apply_failed reason: {NOT_CODE}, {EXC}"]
    assert _lines(unseen) == ["tick.py:5 other.fields"]
