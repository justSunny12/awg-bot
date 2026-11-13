"""Сторожа-потолки: событие не несёт текста — причина едет кодом, слова собирает тот, кто показывает.

Событие читают все интерфейсы и журнал; его поля — факты. Счета:

- поле причины без кода в каталоге `awgbot/proto/events.toml`: поле с именем причины (`reason`,
  `error`, `why`, `cause`, `detail` и имена с такими хвостами — `back_why`, `peer_why`), у
  которого тип — не код причины (`reason_code`, `list<reason_code>`). Закрытый перечень
  «событие[.вариант] поле тип» — `tests/fixtures/arch_down_event_reason_text.txt`. Поле типа
  «текст ошибки системы» (`SYSTEM_TEXT_TYPE` ниже) в перечень не идёт: вывод скрипта и текст
  исключения — отдельный тип, который показывают отдельной обрезанной строкой; пока такого
  типа в каталоге нет, и пропускать нечего;
- поля готовой разметки (`marked`, `list<marked>`) и поля свободной строки (`str`, `list<str>`)
  в каталоге — числом: новое поле получает тип по смыслу (ссылка, адрес, версия, код причины);
- место выпуска события, которое кладёт в поле текст, — в модулях агента и прежних слоях
  (`awgbot/**` без бота, `render`, `proto` и службы хоста), перечень «файл число» —
  `tests/fixtures/arch_down_event_text_emits.txt`. Выпуск — вызов `.emit(…)`, передача
  его на исполнение (`to_thread(x.emit, …)`, `partial`), вызов под другим именем (`send =
  x.emit`, `getattr(x, "emit")`, импорт имени). Поля разбираются там, где собраны: литералом,
  именем с записями по ключу и `update`, функцией того же файла, параметром (по вызовам в
  файле), вливанием `**`. Значение (и то, что присвоено именам в нём) — текст, когда в нём:
  текст исключения (`str(e)`, `repr`, f-строка, `%`, `e.args`, `e.stderr`); текст ошибки под
  именем (`str(…)` и f-строка над `error`, `err`, `tail`, `stderr`, `detail`); литерал с
  кириллицей; имя из пакета слов (`awgbot.render`, тексты бота, `textfmt`, модули `texts` и
  `words`; пояс и разбор времени из `render` — не слова); и поле причины, наполненное не
  кодом (не литерал-слово, не константа, не выбор из них), когда тип поля в каталоге — не код
  причины или событие названо переменной. У поля типа «текст ошибки системы» текст
  исключения, текст ошибки и причина не кодом — не нарушение; фраза и слова — нарушение и там;
- выпуски, поля которых собраны не в этом файле (словарь из чужой функции, из таблицы по
  ключу), — числом: там сторож значений не видит.

Вне сторожа: текст, пришедший значением из другого файла под именем без признаков (параметр
функции, которую зовут снаружи; поле объекта) — кроме поля причины, которое судится по типу
каталога; поле с текстом, названное не как причина (`note`, `info`) и наполненное так же.

Цена ошибки: причина срыва переезда или отказа шлюза уходит во второй интерфейс и в письмо
русской фразой и текстом исключения с путями хоста; формулировку не поменять без правки
модуля, а клиент не может по ней выбрать ни слова, ни действие. Всё только убывает.
"""
from __future__ import annotations

import ast
import functools
import re
import tomllib
from typing import Mapping

import pytest

from tests.archkit import (CYRILLIC, ROOT, Flow, Place, _relative, closed_list_problems, counted_list_problems,
                           flow_of, last_name, planted, product_trees, reach, shape_of)

pytestmark = pytest.mark.unit

EVENTS = ROOT / "awgbot" / "proto" / "events.toml"
REASON_LIST = ROOT / "tests" / "fixtures" / "arch_down_event_reason_text.txt"
EMITS_LIST = ROOT / "tests" / "fixtures" / "arch_down_event_text_emits.txt"

SYSTEM_TEXT_TYPE = "os_text"                            # тип поля «текст ошибки системы»: в каталоге его пока нет
CODE_TYPE = "reason_code"

REASON_FIELDS = 37                                      # строк перечня полей причины без кода — только вниз
MARKED_FIELDS = 3                                       # полей готовой разметки в каталоге — только вниз
FREE_STRING_FIELDS = 123                                # полей `str` и `list<str>` в каталоге — только вниз
UNSEEN_FIELDS = 8                                       # выпусков с полями, собранными вне файла, — только вниз

Catalog = Mapping[str, Mapping[str, Mapping[str, str]]]  # событие → вариант ("" — общие поля) → поле → тип

_REASON_NAMES = frozenset({"reason", "error", "why", "cause", "detail", "err", "failure"})
_REASON_ENDS = ("_reason", "_error", "_why", "_cause", "_detail")
_WORD = re.compile(r"[a-z0-9_]*")
_EXC_NAMES = frozenset({"e", "ex", "exc", "err", "error"})
_EXC_ATTRS = frozenset({"args", "stderr", "stdout", "output", "strerror", "msg", "message", "reason"})
_ERR_NAMES = frozenset({"err", "stderr", "stdout", "tail", "detail", "traceback"})
_TEXT_CALLS = frozenset({"str", "repr", "format", "join", "format_exc", "format_exception"})
# пакеты слов: всё, что оттуда взято, — слова для человека; пояс и разбор времени — нет
_WORDS = ("awgbot.render", "awgbot.bot", "awgbot.util.textfmt")
_NOT_WORDS = ("awgbot.render.timeutil", "awgbot.render.moment")
_WORDS_TAILS = frozenset({"texts", "_texts", "words", "_words"})
_BY_NAME = frozenset({"getattr", "attrgetter", "methodcaller"})
# здесь событий не выпускают: любое обращение к `.emit` вне модулей агента считает сторож прежних слоёв
_NOT_EMITTERS = ("awgbot/bot/", "awgbot/render/", "awgbot/proto/", "awgbot/core/")

EXC, ERR, PHRASE, WORDS, NOT_CODE = "текст исключения", "текст ошибки", "фраза", "слова", "причина не кодом"
_SYSTEM = frozenset({EXC, ERR, NOT_CODE})


# ── каталог ─────────────────────────────────────────────────────────────────

def catalog_of(text: str) -> Catalog:
    """Поля событий из текста каталога — без загрузчика продукта."""
    out: dict[str, dict[str, Mapping[str, str]]] = {}
    for kind, body in tomllib.loads(text).items():
        if not isinstance(body, dict):
            continue
        out[kind] = {"": dict(body.get("fields", {}))}
        for variant, over in (body.get("variant") or {}).items():
            if isinstance(over, dict) and over.get("fields"):
                out[kind][variant] = dict(over["fields"])
    return out


@functools.lru_cache(maxsize=1)
def product_catalog() -> Catalog:
    return catalog_of(EVENTS.read_text(encoding="utf-8"))


def base_type(kind: str) -> str:
    """Тип без `?` и без `list<…>`."""
    kind = kind.removesuffix("?")
    return kind[5:-1] if kind.startswith("list<") and kind.endswith(">") else kind


def names_a_reason(name: str) -> bool:
    return name in _REASON_NAMES or name.endswith(_REASON_ENDS)


def _fields(catalog: Catalog) -> list[tuple[str, str, str]]:
    return [(f"{kind}.{variant}" if variant else kind, name, typ)
            for kind, variants in catalog.items() for variant, fields in variants.items()
            for name, typ in fields.items()]


def reason_text_fields(catalog: Catalog) -> list[str]:
    """Поля причины, тип которых — не код причины и не текст ошибки системы."""
    return [f"{where} {name} {typ}" for where, name, typ in _fields(catalog)
            if names_a_reason(name) and base_type(typ) not in (CODE_TYPE, SYSTEM_TEXT_TYPE)]


def fields_of_type(catalog: Catalog, *types: str) -> list[str]:
    return [f"{where} {name} {typ}" for where, name, typ in _fields(catalog) if base_type(typ) in types]


# ── места выпуска ───────────────────────────────────────────────────────────

def _is_emit(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "emit"


def _emit_by_name(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and last_name(node.func) in _BY_NAME
            and any(isinstance(a, ast.Constant) and a.value == "emit" for a in node.args))


def _emit_names(tree: ast.Module) -> set[str]:
    """Имена, под которыми в файле живёт выпуск: `send = x.emit`, `getattr(x, "emit")`, импорт."""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and (_is_emit(node.value) or _emit_by_name(node.value)):
            out |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.ImportFrom):
            out |= {a.asname or a.name for a in node.names if a.name == "emit"}
    return out


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def emits(tree: ast.Module, calls: list[ast.Call]) -> list[tuple[ast.Call, ast.expr | None, ast.expr | None]]:
    """(вызов, выражение имени события, выражение полей) каждого выпуска в файле."""
    names = _emit_names(tree)
    out = []
    for node in calls:
        f = node.func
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


def _kinds(flow: Flow, expr: ast.expr | None) -> set[str]:
    """Имена событий, которыми может быть выражение; не видно — пусто."""
    if expr is None:
        return set()
    out = set()
    for src in flow.sources(expr):
        name = src.value if isinstance(src, ast.Constant) and isinstance(src.value, str) else last_name(src)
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


def text_emits(trees: Mapping[str, ast.Module], catalog: Catalog) -> tuple[list[Place], list[Place]]:
    """(поля событий с текстом, выпуски с полями, собранными вне файла)."""
    texts: list[Place] = []
    unseen: list[Place] = []
    for rel, tree in trees.items():
        if rel.startswith(_NOT_EMITTERS) or "emit" not in shape_of(trees, rel).words:
            continue
        flow, excs, words = flow_of(trees, rel), _exc_names(tree), _word_names(rel, tree)
        found: dict[tuple[int, str], tuple[int, set[str], set[str]]] = {}     # одно значение — одно место
        for call, kind, fields in emits(tree, shape_of(trees, rel).calls):
            kinds = _kinds(flow, kind)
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

def test_reason_fields_without_a_code_in_the_catalog_are_a_closed_list():
    grown, gone = closed_list_problems(reason_text_fields(product_catalog()), REASON_LIST, REASON_FIELDS)
    assert not grown, ("поле причины в каталоге событий — не код: дай ему тип reason_code, слова по коду соберёт "
                       f"шаблон; вывод системы — отдельным типом {SYSTEM_TEXT_TYPE}:\n" + grown)
    assert not gone, gone


def test_marked_and_free_string_fields_of_the_catalog_only_go_down():
    for what, found, ceiling in (("готовой разметки", fields_of_type(product_catalog(), "marked"), MARKED_FIELDS),
                                 ("свободной строки", fields_of_type(product_catalog(), "str"), FREE_STRING_FIELDS)):
        assert len(found) <= ceiling, (f"полей {what} в каталоге событий стало {len(found)} при потолке {ceiling} — "
                                       "новому полю дай тип по смыслу (ссылка, адрес, версия, код причины):\n  "
                                       + "\n  ".join(found))
        assert len(found) == ceiling, f"полей {what} стало меньше — опусти потолок до {len(found)} (записано {ceiling})"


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


# ── сторож видит подложенное ────────────────────────────────────────────────

_CATALOG = """
[evt_gateway_apply_failed]
variants = ["refused", "crashed"]
[evt_gateway_apply_failed.fields]
slot = "slot"
reason = "str"
back_why = "str?"
note = "str"
[evt_gateway_apply_failed.variant.crashed]
fields = { error = "list<str>", cause = "reason_code" }

[evt_gateway_apply_done]
[evt_gateway_apply_done.fields]
reason = "reason_code?"
skipped = "list<reason_code>"
rows = "list<marked>"
label = "marked?"

[evt_gateway_script_failed]
[evt_gateway_script_failed.fields]
reason = "reason_code"
detail = "%s"
tail = "%s?"
""" % (SYSTEM_TEXT_TYPE, SYSTEM_TEXT_TYPE)


def _lines(places: list[Place]) -> list[str]:
    return sorted(f"{p.file.rpartition('/')[2]}:{p.line} {p.what}" for p in places)


def test_the_guard_sees_reason_fields_without_a_code_and_spares_codes_and_system_text():
    catalog = catalog_of(_CATALOG)
    assert reason_text_fields(catalog) == [
        "evt_gateway_apply_failed reason str", "evt_gateway_apply_failed back_why str?",
        "evt_gateway_apply_failed.crashed error list<str>"]
    assert fields_of_type(catalog, "marked") == ["evt_gateway_apply_done rows list<marked>",
                                                 "evt_gateway_apply_done label marked?"]
    assert fields_of_type(catalog, "str") == [
        "evt_gateway_apply_failed reason str", "evt_gateway_apply_failed back_why str?",
        "evt_gateway_apply_failed note str", "evt_gateway_apply_failed.crashed error list<str>"]


def test_the_reason_list_is_closed_both_ways(tmp_path, monkeypatch):
    """Новое поле причины строкой — рост с названным полем; поле, ставшее кодом, — «сними строку»
    и «опусти потолок»."""
    import tests.archkit as kit
    monkeypatch.setattr(kit, "ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("# пояснение\nevt_a reason str\nevt_b reason str?\n", encoding="utf-8")
    grown, gone = closed_list_problems(["evt_a reason str", "evt_c error str"], path, 2)
    assert grown.splitlines() == ["  нет в перечне list.txt: evt_c error str"]
    assert gone.splitlines() == ["  больше не находится — сними строку из list.txt: evt_b reason str?"]
    path.write_text("evt_a reason str\n", encoding="utf-8")
    assert closed_list_problems(["evt_a reason str"], path, 2) == (
        "", "  строк в list.txt стало меньше — опусти потолок до 1 (записано 2)")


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
        awgbot__runtime__b="from awgbot.agent.kernel.events.queue import emit\n"
                           "def tick(ev, e):\n"
                           "    emit(ev.evt_gateway_apply_failed, 'refused', {'reason': str(e)})\n",
        awgbot__bot__c="def f(self, ev, e):\n    self.events.emit(ev.evt_gateway_apply_failed, '', {'reason': str(e)})\n")
    texts, unseen = text_emits(trees, catalog_of(_CATALOG))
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
    assert text_emits(trees, catalog_of(_CATALOG)) == ([], [])


def test_a_phrase_or_words_in_a_system_text_field_is_still_text():
    """Тип текста ошибки системы пропускает вывод системы, а не фразу для человека."""
    trees = planted(
        awgbot__agent__x__a="from awgbot.proto import events as ev\nfrom awgbot.render import gateway as words\n"
                            "def f(self, e):\n"
                            "    self.events.emit(ev.evt_gateway_script_failed, '',\n"
                            "                     {'reason': 'script', 'detail': f'скрипт отказал: {e}',\n"
                            "                      'tail': words.tail_of(e)})\n")
    texts, _ = text_emits(trees, catalog_of(_CATALOG))
    assert _lines(texts) == [f"a.py:5 evt_gateway_script_failed detail: {PHRASE}",
                             f"a.py:6 evt_gateway_script_failed tail: {WORDS}"]


def test_a_reason_of_an_event_the_guard_cannot_name_is_judged_as_not_a_code():
    """Имя события пришло переменной — тип поля не узнать: причина не литералом считается текстом."""
    trees = planted(awgbot__domain__a="def f(events, kind, why):\n    events.emit(kind, '', {'reason': why, 'cause': 'io'})\n")
    texts, _ = text_emits(trees, catalog_of(_CATALOG))
    assert _lines(texts) == [f"a.py:2 ? reason: {NOT_CODE}"]


def test_fields_built_in_another_file_are_reported_as_unseen():
    trees = planted(awgbot__agent__x__a="from awgbot.proto import events as ev\nfrom awgbot.agent.x._say import fields_of\n"
                                        "def f(self, slot):\n"
                                        "    self.events.emit(ev.evt_gateway_apply_done, '', fields_of(slot))\n"
                                        "    self.events.emit(ev.evt_gateway_apply_done, '', self.table[slot])\n"
                                        "    self.events.emit(ev.evt_gateway_apply_done)\n")
    texts, unseen = text_emits(trees, catalog_of(_CATALOG))
    assert texts == [] and _lines(unseen) == ["a.py:4 fields_of(slot)", "a.py:5 self.table[slot]"]


def test_the_emit_list_tells_a_new_text_from_a_removed_one(tmp_path, monkeypatch):
    """Новый текст в поле события — рост с файлом и строкой; поле переведено на код — «опусти»,
    файл без текста — «сними строку»."""
    import tests.archkit as kit
    monkeypatch.setattr(kit, "ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("awgbot/agent/x/a.py 2\n", encoding="utf-8")
    head = "from awgbot.proto import events as ev\ndef f(self, e, why):\n"
    two = head + ("    self.events.emit(ev.evt_gateway_apply_failed, 'refused', {'reason': str(e)})\n"
                  "    self.events.emit(ev.evt_gateway_apply_failed, 'refused', {'note': 'шлюз занят'})\n")
    catalog = catalog_of(_CATALOG)

    def problems(src: str) -> tuple[str, str]:
        return counted_list_problems(text_emits(planted(awgbot__agent__x__a=src), catalog)[0], path)

    assert problems(two) == ("", "")
    more = two + "    self.events.emit(ev.evt_gateway_apply_failed, 'refused', {'reason': f'{e}'})\n"
    assert problems(more) == ("  awgbot/agent/x/a.py: стало 3 при потолке 2 — новое место среди строк 3, 4, 5", "")
    less = two.replace("{'reason': str(e)}", "{'reason': 'busy'}")
    assert problems(less) == ("", "  awgbot/agent/x/a.py: стало меньше — опусти потолок до 1 (записано 2) в list.txt")
    none = head + "    self.events.emit(ev.evt_gateway_apply_done, '', {'reason': why})\n"
    assert problems(none) == ("", "  awgbot/agent/x/a.py: больше не находится — сними строку из list.txt")
