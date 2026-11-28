"""Сторожа-потолки: текст вместо кода — решений по фразе отказа и фраз через договор не прибавляется.

Отказ между частями — код (`busy`, `timeout`, причина из реестра слов), а фразу для человека
собирает тот, кто показывает. Три счёта:

- решение по тексту отказа или вывода в `awgbot/agent/**` — закрытый перечень `down_text_decisions.txt` рядом. Эвристика (по AST):
  (а) литерал с кириллицей в проверке `"…" in X` / `not in`, `X.startswith("…")` /
  `.endswith`, в образце `re.compile/search/match/fullmatch/findall/finditer/sub/split` —
  над любым значением: русская фраза в условии — всегда чья-то фраза для человека;
  (б) литерал без кириллицы в `"…" in X` и `X.startswith/endswith("…")`, когда `X` похоже на
  текст отказа или вывода: имя `out`, `msg`, `text` или имя с `err` (и атрибут с таким
  именем), `str(e)` над именем исключения (`e`, `exc`, `ex`, `error`, имя с `err`), `.args`;
  обёртки `.lower()/.upper()/.strip()/.casefold()` и подписка `X[…]` снимаются.
  Ложные срабатывания (б) — `msg` и `out` бывают словарём провода, `text` — вводом человека
  или датой — стоят в том же перечне с пояснением после `  # `; в потолок идут только строки
  без пояснения. Вне сторожа: регулярное выражение без кириллицы (разбор файлов конфигурации
  по `text`), сравнение `==` с целой фразой, поиск по значению с другим именем;
- текст через договор: `detail=str(…)`, `"detail": str(…)`, `via=str(…)`, `"via": str(…)` в
  `awgbot/agent/**` — текст исключения уезжает полем ответа, и вызывающий показывает или
  разбирает его как есть;
- кириллица в `raise` и `return` модулей агента, которые уходят наружу (вне вызовов журнала `log.*`;
  f-строка — один литерал), — фраза для человека рождается в агенте, а не у того, кто показывает. По
  подпакетам. Наружу уходят: `raise` отказа — `ApiError`, `RemoteError` или вызов сборщика отказа
  (функция с параметром `why`, строящая отказ, — `test_down_refusal_codes.Builders`); `return` операции
  договора — функции или метода с именем метода протокола из `api.py` своего подпакета; `return`, в
  значении которого стоит отказ или класс договора (объявленный в `model.py` или пакете `model/`
  агента). Прочие исключения (ошибки сборки, инварианты ядра, разбор значений) и ответы внутренних
  функций — строка журнала, как `log.*`, вне счёта: их текст, уехавший в договор через `str(e)`,
  ловят соседние сторожа (данные отказа, `detail=str(…)` здесь, поля событий).

Цена ошибки: вычитка меняет слово во фразе — и условие, искавшее это слово, молча перестаёт
срабатывать: повтор занятой обвязки не назначается, отказ приглашения показывается общей
ошибкой; ни один сторож границ этого не видит. Всё только убывает.
"""
from __future__ import annotations

import ast
from typing import Mapping


from tests5.arch.test_down_refusal_codes import Builders
from tests5.kit.arch import (CYRILLIC, ROOT, Place, ceiling_problems, data_lines, last_name, planted, product_trees,
                           total_problems)


AGENT = "awgbot/agent/"
SCOPE = (AGENT,)
DECISIONS_LIST = ROOT / "tests5" / "arch" / "down_text_decisions.txt"
NOTE = "  # "

DECISIONS_CEILING = 0                                   # строк перечня без пояснения — только вниз
EXCUSED_CEILING = 3                                    # строк с пояснением (ложные срабатывания) — только вниз
DETAIL_TEXTS = 0                                       # `detail=str(…)` и `via=str(…)` в агенте — только вниз
# литералов с кириллицей в `raise` и `return`, уходящих наружу, по подпакетам агента — только вниз
CYRILLIC_RESULTS: dict[str, int] = {}
# сторож не зелёный по пустоте: подпакетов с `api.py`, операций в них и классов договора — не меньше (0,8 от счёта)
OPS_PACKAGES = 18
OPS_NAMES = 400
CONTRACT_CLASSES = 226

_TEXT_NAMES = frozenset({"out", "msg", "text"})
_EXC_NAMES = frozenset({"e", "exc", "ex", "error"})
_UNWRAP = frozenset({"lower", "upper", "strip", "casefold"})
_ENDS = frozenset({"startswith", "endswith"})
_RE = frozenset({"compile", "search", "match", "fullmatch", "findall", "finditer", "sub", "split"})
_LOGS = frozenset({"log", "logger", "logging", "_log"})
_REFUSALS = frozenset({"ApiError", "RemoteError"})


def _text(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _texts(node: ast.expr) -> list[str] | None:
    """Литерал или кортеж литералов (как у `startswith`); иное — None."""
    one = _text(node)
    if one is not None:
        return [one]
    if isinstance(node, ast.Tuple) and node.elts:
        many = [_text(e) for e in node.elts]
        return None if None in many else [s for s in many if s is not None]
    return None


def looks_like_refusal_text(node: ast.expr) -> bool:
    """Значение похоже на текст отказа или вывода — эвристика (б) из шапки."""
    while True:
        if isinstance(node, ast.Subscript):
            node = node.value
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _UNWRAP):
            node = node.func.value
        else:
            break
    if isinstance(node, ast.Call):
        arg = node.args[0] if node.args else None
        return (isinstance(node.func, ast.Name) and node.func.id == "str" and isinstance(arg, ast.Name)
                and (arg.id in _EXC_NAMES or "err" in arg.id.lower()))
    if isinstance(node, ast.Attribute) and node.attr == "args":
        return True                                          # e.args — текст исключения
    name = last_name(node)
    return bool(name) and (name in _TEXT_NAMES or "err" in name.lower())


def text_decisions(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Проверки по тексту отказа или вывода в агенте; «что» места — само выражение."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(SCOPE):
            continue
        for node in ast.walk(tree):
            hit = False
            if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn)):
                lit = _text(node.left)
                hit = lit is not None and (bool(CYRILLIC.search(lit)) or looks_like_refusal_text(node.comparators[0]))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
                lits = _texts(node.args[0])
                if node.func.attr in _ENDS and lits is not None:
                    hit = any(CYRILLIC.search(s) for s in lits) or looks_like_refusal_text(node.func.value)
                elif node.func.attr in _RE and last_name(node.func.value) == "re" and lits is not None:
                    hit = any(CYRILLIC.search(s) for s in lits)
            if hit:
                out.append(Place(rel, node.lineno, ast.unparse(node)))
    return out


def decision_lines(places: list[Place]) -> set[str]:
    return {f"{p.file} :: {p.what}" for p in places}


def decision_problems(found: set[str], listed: list[str]) -> tuple[list[str], list[str]]:
    """(нет в перечне, больше не находится) — строка перечня сверяется без пояснения."""
    entries = [ln.split(NOTE, 1)[0].rstrip() for ln in listed]
    return sorted(found - set(entries)), sorted(set(entries) - found)


def _is_str_call(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str"


def detail_texts(trees: Mapping[str, ast.Module]) -> list[Place]:
    """`detail=str(…)` / `via=str(…)` именованным аргументом и ключом словаря в модулях агента."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(AGENT):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg in ("detail", "via") and _is_str_call(node.value):
                out.append(Place(rel, node.value.lineno, f"{node.arg}=str(…)"))
            elif isinstance(node, ast.Dict):
                out += [Place(rel, v.lineno, f'"{_text(k)}": str(…)') for k, v in zip(node.keys, node.values)
                        if _text(k) in ("detail", "via") and _is_str_call(v)]
    return out


def _is_log(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id in _LOGS)


def _cyrillic_literals(node: ast.AST) -> int:
    """Литералов с кириллицей в поддереве без вызовов журнала; f-строка — один литерал."""
    n, stack = 0, [node]
    while stack:
        cur = stack.pop()
        if _is_log(cur):
            continue
        if isinstance(cur, ast.JoinedStr):
            n += any(CYRILLIC.search(_text(v) or "") for v in cur.values)
            stack += [v.value for v in cur.values if isinstance(v, ast.FormattedValue)]
            continue
        n += bool(CYRILLIC.search(_text(cur) or "")) if isinstance(cur, ast.expr) else 0
        stack += list(ast.iter_child_nodes(cur))
    return n


def _package(rel: str) -> str:
    head, sep, _ = rel[len(AGENT):].partition("/")
    return head if sep else ""


def operations(trees: Mapping[str, ast.Module]) -> dict[str, set[str]]:
    """Имена операций договора по подпакету агента: методы классов-протоколов в его `api.py`."""
    out: dict[str, set[str]] = {}
    for rel, tree in trees.items():
        if not (rel.startswith(AGENT) and rel.endswith("/api.py")):
            continue
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and any(last_name(b) == "Protocol" for b in cls.bases):
                out.setdefault(_package(rel), set()).update(
                    f.name for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return out


def contract_classes(trees: Mapping[str, ast.Module]) -> set[str]:
    """Классы договора модулей агента: объявленные в `model.py` и в пакетах `model/`."""
    return {n.name for rel, tree in trees.items()
            if rel.startswith(AGENT) and (rel.endswith("/model.py") or "/model/" in rel)
            for n in tree.body if isinstance(n, ast.ClassDef)}


def cyrillic_results(trees: Mapping[str, ast.Module]) -> list[Place]:
    """По месту на каждый литерал с кириллицей в `raise` и `return` модулей агента, которые уходят наружу."""
    b = Builders(trees)
    ops, models = operations(trees), contract_classes(trees)

    def refusal(rel: str, call: ast.expr | None) -> bool:
        return isinstance(call, ast.Call) and (last_name(call.func) in _REFUSALS or b.of(rel, call) is not None)

    out = []
    for rel, tree in trees.items():
        if not rel.startswith(AGENT):
            continue
        own = ops.get(_package(rel), set())
        funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        named = {id(r): f.name for f in funcs for r in ast.walk(f) if isinstance(r, ast.Return)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Raise):
                outward = refusal(rel, node.exc)
            elif isinstance(node, ast.Return):
                calls = [c for c in ast.walk(node) if isinstance(c, ast.Call)]
                outward = (named.get(id(node)) in own or any(refusal(rel, c) for c in calls)
                           or any(last_name(c.func) in models for c in calls))
            else:
                continue
            if outward:
                kind = "raise" if isinstance(node, ast.Raise) else "return"
                out += [Place(rel, node.lineno, kind)] * _cyrillic_literals(node)
    return out


# ── потолки ─────────────────────────────────────────────────────────────────

def test_decisions_by_the_text_of_a_refusal_are_a_closed_list():
    listed = data_lines(DECISIONS_LIST)
    new, gone = decision_problems(decision_lines(text_decisions(product_trees())), listed)
    assert not new, ("условие по тексту отказа или вывода — решай по коду отказа, а не по фразе; ложное срабатывание "
                     f"впиши в {DECISIONS_LIST.name} с пояснением после «  # »:\n  " + "\n  ".join(new))
    assert not gone, f"больше не находится — сними строки из {DECISIONS_LIST.name}:\n  " + "\n  ".join(gone)
    assert len(listed) == len(set(listed)), "строки перечня — без повторов"
    real = [ln for ln in listed if NOTE not in ln]
    assert len(real) <= DECISIONS_CEILING, f"решений по тексту в перечне {len(real)} при потолке {DECISIONS_CEILING}"
    assert len(real) == DECISIONS_CEILING, f"решений по тексту стало меньше — опусти потолок до {len(real)}"
    excused = len(listed) - len(real)
    assert excused <= EXCUSED_CEILING, f"ложных срабатываний в перечне {excused} при потолке {EXCUSED_CEILING}"
    assert excused == EXCUSED_CEILING, f"ложных срабатываний стало меньше — опусти потолок до {excused}"


def test_exception_texts_sent_through_a_contract_only_go_down():
    grown, slack = total_problems(detail_texts(product_trees()), DETAIL_TEXTS)
    assert not grown, ("текст исключения уезжает полем ответа — отдай код причины, слова соберёт тот, "
                       "кто показывает:\n" + grown)
    assert not slack, slack


def test_cyrillic_in_raise_and_return_of_agent_modules_only_goes_down():
    grown, slack = ceiling_problems(cyrillic_results(product_trees()), CYRILLIC_RESULTS)
    assert not grown, ("фраза для человека в `raise`/`return` модуля агента — отказ называют кодом причины, "
                       "слова — у того, кто показывает:\n" + grown)
    assert not slack, slack


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_planted_decisions_by_text():
    trees = planted(
        awgbot__agent__x__a="import re\n_LATE = re.compile('не отработал за (\\\\d+) с')\n"
                            "def f(out, e, line, self):\n"
                            "    if 'служба хоста занята' in out or 'занята' in str(e):\n        return 1\n"
                            "    if line.startswith('ОШИБКА') or line.endswith(('нет', 'no')):\n        return 2\n"
                            "    if 'same' not in out.lower() or '(timeout' in self.last_error:\n        return 3\n"
                            "    if 'no such' in str(e) or 'x' in e.args[0] or str(err).startswith('E'):\n        return 4\n"
                            "    return re.search('отказ', line)\n",
        awgbot__agent__y__b="def g(msg):\n    return 'cfg' in msg\n",
        awgbot__core__c="def g(out):\n    return 'занята' in out\n")
    assert sorted((p.file.rpartition("/")[2], p.line, p.what) for p in text_decisions(trees)) == sorted([
        ("a.py", 2, "re.compile('не отработал за (\\\\d+) с')"),
        ("a.py", 4, "'служба хоста занята' in out"), ("a.py", 4, "'занята' in str(e)"),
        ("a.py", 6, "line.startswith('ОШИБКА')"), ("a.py", 6, "line.endswith(('нет', 'no'))"),
        ("a.py", 8, "'same' not in out.lower()"), ("a.py", 8, "'(timeout' in self.last_error"),
        ("a.py", 10, "'no such' in str(e)"), ("a.py", 10, "'x' in e.args[0]"), ("a.py", 10, "str(err).startswith('E')"),
        ("a.py", 12, "re.search('отказ', line)"),
        ("b.py", 2, "'cfg' in msg")])


def test_checks_of_ordinary_values_are_not_decisions_by_text():
    trees = planted(awgbot__agent__x__a="import re\n"
                                        "def f(name, row, out, kinds, n):\n"
                                        "    if 'gw' in name or name.startswith('gw_') or 'k' in row:\n        return 1\n"
                                        "    if out == 'готово' or name in ('да', 'нет') or '.' in str(n):\n        return 2\n"
                                        "    return re.search('^Address = (.+)$', out), kinds.search('x'), name in out\n"
                                        "def g(args):\n    return args[1].startswith('--conf-file=')\n")
    assert text_decisions(trees) == []


def test_a_listed_line_is_matched_without_its_note():
    found = {"awgbot/agent/x/a.py :: 'cfg' in msg", "awgbot/agent/x/a.py :: 'занята' in out"}
    listed = ["awgbot/agent/x/a.py :: 'cfg' in msg  # msg — словарь сообщения канала", "awgbot/agent/x/b.py :: 'x' in out"]
    assert decision_problems(found, listed) == (["awgbot/agent/x/a.py :: 'занята' in out"],
                                                ["awgbot/agent/x/b.py :: 'x' in out"])


def test_the_guard_sees_planted_texts_sent_through_a_contract():
    trees = planted(awgbot__agent__x__a="def f(e, port):\n    raise ApiError('failed', why='x', detail=str(e))\n"
                                        "def g(e):\n    return {'ok': False, 'detail': str(e), 'via': str(e.port)}\n"
                                        "def h(e):\n    return failed(via=str(e)), failed(detail=CODE), {'detail': e.code}\n",
                    awgbot__core__b="def f(e):\n    return dict(detail=str(e))\n")
    assert sorted((p.line, p.what) for p in detail_texts(trees)) == [
        (2, "detail=str(…)"), (4, '"detail": str(…)'), (4, '"via": str(…)'), (6, "via=str(…)")]


_OUTWARD = dict(
    awgbot__agent__x__api="from typing import Protocol\nclass Api(Protocol):\n    def put(self, n: int) -> str: ...\n",
    awgbot__agent__x__model="class Answer:\n    pass\n",
    awgbot__agent__x___refuse="from awgbot.proto.errors import ApiError\n"
                              "def failed(why, **data):\n    return ApiError('failed', {'why': why, **data})\n",
    awgbot__agent__x__ops='from ._refuse import failed\nfrom .model import Answer\n'
                          'def put(n):\n    """Докстринг по-русски — не в счёт."""\n'
                          "    log.warning('журнал: %s', n)\n"
                          "    if n:\n        raise ApiError('failed', {'why': f'слот {n} занят: {why(\"нет места\")}'})\n"
                          "    if n > 1:\n        return False, 'шлюз не отвечает'\n"
                          "    if n > 2:\n        return log.info('журнал') or 'ok'\n"
                          "    note = 'просто строка'\n"
                          "    raise failed('busy', note='занято')\n"
                          "def _say(n):\n    return Answer(text='ответ человеку')\n"
                          "def _older(n):\n    return ApiError('failed', {'why': 'слот старше'})\n",
    awgbot__agent__y__ops="def put(n):\n    return 'не операция своего подпакета'\n")


def test_the_guard_counts_planted_cyrillic_that_goes_outward():
    """Видит: отказ (свой класс и сборщик), ответ операции из `api.py`, ответ с классом договора и с отказом."""
    got = [(p.file.rpartition("/")[2], p.line, p.what) for p in cyrillic_results(planted(**_OUTWARD))]
    assert sorted(got) == [("ops.py", 7, "raise"), ("ops.py", 7, "raise"), ("ops.py", 9, "return"),
                           ("ops.py", 13, "raise"), ("ops.py", 15, "return"), ("ops.py", 17, "return")]


def test_the_guard_leaves_journal_lines_in_raise_and_return():
    """Пропускает: исключения сборки и разбора, ответы внутренних функций, чужие подпакеты, не агент."""
    trees = planted(awgbot__agent__x__api="from typing import Protocol\nclass Api(Protocol):\n    def put(self): ...\n",
                    awgbot__agent__x__ops="def problem(n):\n    if n:\n        return 'нет такта'\n"
                                          "    raise AssemblyError(f'порт {n} — не этой сборки')\n"
                                          "def _parse(raw):\n    raise ValueError('адрес не по форме')\n"
                                          "def put():\n    raise ApiError('failed', {'why': 'busy'})\n",
                    awgbot__agent__y__ops="def put():\n    return 'не операция: api.py у подпакета x'\n",
                    awgbot__core__b="def f():\n    raise ApiError('failed', {'why': 'не агент'})\n")
    assert cyrillic_results(trees) == []


def test_a_planted_outward_phrase_in_the_product_breaks_the_ceiling():
    """Красный случай на настоящем дереве: фраза в отказе операции модуля обновлений — сверх потолка."""
    trees = dict(product_trees())
    trees["awgbot/agent/updates/_planted.py"] = ast.parse(
        "from awgbot.proto.errors import ApiError\ndef f():\n    raise ApiError('failed', {'why': 'нет сети'})\n")
    grown, _ = ceiling_problems(cyrillic_results(trees), CYRILLIC_RESULTS)
    assert "awgbot/agent/updates" in grown


def test_the_walk_sees_the_files_and_the_results_of_the_agent():
    """Сторож не зелёный по пустоте: файлов агента — сотни, `raise` и `return` в них — тысячи."""
    trees = product_trees()
    agent = [rel for rel in trees if rel.startswith(AGENT)]
    assert len(agent) >= 500, f"файлов агента в обходе {len(agent)} — сторож смотрит не туда"
    assert sum(isinstance(n, (ast.Raise, ast.Return)) for rel in agent for n in ast.walk(trees[rel])) >= 3000
    ops = operations(trees)
    assert len(ops) >= OPS_PACKAGES and sum(map(len, ops.values())) >= OPS_NAMES, (
        "операций договора в обходе мало — сторож кириллицы считает не то")
    assert len(contract_classes(trees)) >= CONTRACT_CLASSES, "классов договора в обходе мало"
