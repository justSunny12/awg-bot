"""Сторожа-потолки: прежние слои не делают работу модулей агента и не тянут за собой бота.

- Событие выпускает модуль. Обращение к `.emit` очереди событий — вызовом, передачей на
  исполнение (`to_thread(events.emit, …)`), именем через `getattr`/`attrgetter`/`methodcaller`,
  импортом имени — вне пакетов модулей `awgbot/agent/<модуль>/`. Что случилось в области и
  кому об этом сказать, решает её владелец; событие, выпущенное прежним слоем, планировщиком
  или сборкой, — правило области без владельца. Ядро агента (там очередь объявлена) не
  считается. Перечень «файл число» — `tests/fixtures/arch_down_emit_outside.txt`.
- `runtime` без бота. Импорт `awgbot.bot…` из `awgbot/runtime/**` — при импорте модуля, лениво
  внутри функции, строкой (`import_module`, путь подмены). Сторож нижних слоёв
  (`test_layer_no_bot_imports.py`) слой `runtime` не проверяет: в нём процессы, которым
  предстоит стать агентом без Telegram. Перечень «файл → что (как)» —
  `tests/fixtures/arch_down_runtime_bot.txt`.
- Переходник не ходит в базу. Файлы-переходники прежнего слоя к модулям агента
  (`agentports_*.py`, `agentwire.py`, `agentmods.py` под `awgbot/domain/**`): обращение к
  объекту общей базы — атрибут `.db`/`._db` на чём угодно (в том числе взятый в переменную
  или отданный дальше), вызов метода у голого имени `db`, `getattr(…, "db")`. Сторож импортов
  переходников (`test_agentports_fence.py`) этого не видит: база приходит объектом, а не
  импортом. Перечень «файл число» — `tests/fixtures/arch_down_adapter_db.txt`. Тут же —
  импорты хранилищ и закрытого из переходников шлюза (`awgbot/domain/gateway/`), которых тот
  сторож не обходит.

Цена ошибки: уведомление о снятом пире или сорванном обновлении уходит мимо правил адресатов
модуля — не тому или дважды; агент шлюза без бота падает на ленивом импорте в момент вызова;
порт маршрутизации пишет таблицу профилей мимо её владельца — запись без истории и без
журнала пары. Всё только убывает.
"""
from __future__ import annotations

import ast
from typing import Mapping

import pytest

from tests.archkit import (ROOT, Place, _call_name, closed_list_problems, counted_list_problems, module_level,
                           planted, product_trees, tree_imports)

pytestmark = pytest.mark.unit

AGENT = "awgbot/agent/"
RUNTIME = "awgbot/runtime/"
BOT = "awgbot.bot"
EMIT_LIST = ROOT / "tests" / "fixtures" / "arch_down_emit_outside.txt"
RUNTIME_BOT_LIST = ROOT / "tests" / "fixtures" / "arch_down_runtime_bot.txt"
ADAPTER_DB_LIST = ROOT / "tests" / "fixtures" / "arch_down_adapter_db.txt"

RUNTIME_BOT_CEILING = 47                                # строк «файл → что (как)» — только вниз
# импорты хранилищ и закрытого из переходников шлюза — только вниз
GW_ADAPTER_IMPORTS = frozenset({
    "awgbot/domain/gateway/agentports_host.py → awgbot.agent.gw.host._ports",
    "awgbot/domain/gateway/agentports_mon.py → awgbot.agent.health._streak",
    "awgbot/domain/gateway/agentports_reserve.py → awgbot.agent.gw.reserve._ports",
})

_BY_NAME = frozenset({"getattr", "attrgetter", "methodcaller"})
_ADAPTERS = frozenset({"agentwire.py", "agentmods.py"})
_DB = frozenset({"db", "_db"})


def _named(node: ast.AST, names: frozenset[str] | set[str]) -> bool:
    """Вызов `getattr`/`attrgetter`/`methodcaller` с одним из имён строкой."""
    return (isinstance(node, ast.Call) and _call_name(node) in _BY_NAME
            and any(isinstance(a, ast.Constant) and a.value in names for a in node.args))


# ── события вне модулей ─────────────────────────────────────────────────────

def _in_module(rel: str) -> bool:
    """Файл пакета модуля агента или его ядра (`awgbot/agent/<пакет>/…`)."""
    return rel.startswith(AGENT) and rel.count("/") >= 3


def emits_outside(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Обращения к `.emit` вне модулей агента — в любой форме."""
    out = []
    for rel, tree in trees.items():
        if _in_module(rel):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "emit":
                out.append(Place(rel, node.lineno, ast.unparse(node)))
            elif _named(node, {"emit"}):
                out.append(Place(rel, node.lineno, f"{_call_name(node)}(…, 'emit')"))
            elif isinstance(node, ast.ImportFrom) and any(a.name == "emit" for a in node.names):
                out.append(Place(rel, node.lineno, "import emit"))
    return out


# ── runtime → бот ───────────────────────────────────────────────────────────

def _is_bot(name: str) -> bool:
    return name == BOT or name.startswith(BOT + ".")


def runtime_bot(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Импорты слоя бота из `awgbot/runtime/**`; «что» — `цель (при импорте|лениво|строкой)`."""
    out = []
    for rel, tree in trees.items():
        if not rel.startswith(RUNTIME):
            continue
        top = {st.lineno for st in module_level(tree.body) if isinstance(st, (ast.Import, ast.ImportFrom))}
        seen = set()
        for imp in tree_imports(rel, tree, trees):
            if _is_bot(imp.target):
                seen.add((imp.line, imp.target))
                out.append(Place(rel, imp.line, f"{imp.target} ({'при импорте' if imp.line in top else 'лениво'})"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and _is_bot(node.value)
                    and (node.lineno, node.value) not in seen):
                out.append(Place(rel, node.lineno, f"{node.value} (строкой)"))
    return out


def arrows(places: list[Place]) -> set[str]:
    return {f"{p.file} → {p.what}" for p in places}


# ── переходники и база ──────────────────────────────────────────────────────

def is_adapter(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return rel.startswith("awgbot/domain/") and (name.startswith("agentports_") or name in _ADAPTERS)


def adapter_db(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Обращения переходников к объекту общей базы."""
    out = []
    for rel, tree in trees.items():
        if not is_adapter(rel):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in _DB:
                out.append(Place(rel, node.lineno, ast.unparse(node)))
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and isinstance(node.func.value, ast.Name) and node.func.value.id in _DB):
                out.append(Place(rel, node.lineno, ast.unparse(node.func)))
            elif _named(node, _DB):
                out.append(Place(rel, node.lineno, f"{_call_name(node)}(…, 'db')"))
    return out


def _past_the_module(target: str) -> bool:
    """Импорт, которого переходнику нельзя: `sqlite3`, слой базы, хранилище и закрытое модуля агента."""
    if target.split(".")[0] == "sqlite3" or target == "awgbot.infra.db" or target.startswith("awgbot.infra.db."):
        return True
    bits = target.split(".")
    if bits[:2] != ["awgbot", "agent"] or len(bits) < 4 or bits[2] == "kernel":
        return False
    return "store" in bits[3:] or any(b.startswith("_") and not b.startswith("__") for b in bits[3:])


def gw_adapter_imports(trees: Mapping[str, ast.Module]) -> list[Place]:
    return [Place(rel, imp.line, imp.target) for rel, tree in trees.items()
            if is_adapter(rel) and rel.startswith("awgbot/domain/gateway/")
            for imp in tree_imports(rel, tree, trees) if _past_the_module(imp.target)]


# ── потолки ─────────────────────────────────────────────────────────────────

def test_events_emitted_outside_agent_modules_only_go_down():
    grown, slack = counted_list_problems(emits_outside(product_trees()), EMIT_LIST)
    assert not grown, ("событие выпускает не модуль агента — что случилось в области и кому сказать, решает её "
                       "владелец: перенеси выпуск в тело его операции или такта:\n" + grown)
    assert not slack, slack


def test_imports_of_the_bot_from_the_runtime_layer_are_a_closed_list():
    grown, gone = closed_list_problems(arrows(runtime_bot(product_trees())), RUNTIME_BOT_LIST, RUNTIME_BOT_CEILING)
    assert not grown, ("слой runtime тянет слой бота — процесс агента без Telegram упадёт на этом импорте "
                       "(«файл → что (как)»):\n" + grown)
    assert not gone, gone


def test_adapters_reaching_for_the_legacy_database_only_go_down():
    grown, slack = counted_list_problems(adapter_db(product_trees()), ADAPTER_DB_LIST)
    assert not grown, ("переходник к модулю агента берёт объект общей базы — к таблице ходит хранилище её "
                       "владельца, переходник спрашивает модуль его договором:\n" + grown)
    assert not slack, slack


def test_gateway_adapters_importing_stores_and_private_modules_are_a_closed_list():
    found = arrows(gw_adapter_imports(product_trees()))
    new, gone = sorted(found - GW_ADAPTER_IMPORTS), sorted(GW_ADAPTER_IMPORTS - found)
    assert not new, "переходник шлюза берёт хранилище или закрытое модуля агента:\n  " + "\n  ".join(new)
    assert not gone, "больше не импортируется — сними строку перечня:\n  " + "\n  ".join(gone)


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_planted_emits_of_every_form_outside_agent_modules():
    trees = planted(
        awgbot__domain__a="import asyncio\nfrom operator import methodcaller\n"
                          "def f(self, services, events):\n"
                          "    self.agent.events.emit('k')\n"
                          "    asyncio.to_thread(services.agent.events.emit, 'k')\n"
                          "    send = getattr(events, 'emit')\n"
                          "    methodcaller('emit', 'k')(events)\n"
                          "    return send, events.emitted, events.pull('bot')\n",
        awgbot__runtime__b="from awgbot.agent.kernel.events.queue import emit\n",
        awgbot__agent__server="def wire(events):\n    events.emit('k')\n",
        awgbot__agent__x__ops="def f(self):\n    self._events.emit('k')\n",
        awgbot__agent__kernel__events__queue="class Queue:\n    def emit(self, kind):\n        self.log.emit(kind)\n",
        awgbot__bot__c="class H:\n    def emit(self, record):\n        return record\n")
    assert sorted(str(p) for p in emits_outside(trees)) == [
        "awgbot/agent/server.py:2 events.emit",
        "awgbot/domain/a.py:4 self.agent.events.emit",
        "awgbot/domain/a.py:5 services.agent.events.emit",
        "awgbot/domain/a.py:6 getattr(…, 'emit')",
        "awgbot/domain/a.py:7 methodcaller(…, 'emit')",
        "awgbot/runtime/b.py:1 import emit"]


def test_the_guard_sees_planted_imports_of_the_bot_from_runtime():
    trees = planted(
        awgbot__bot____init__="", awgbot__bot__texts="", awgbot__bot__handlers__x="", awgbot__botany="",
        awgbot__runtime__a='"""Тексты раньше брались из awgbot.bot.texts."""\n'
                           "from awgbot.bot import texts\nfrom awgbot.botany import leaf\n"
                           "def f():\n    from awgbot.bot.handlers import x\n    from ..bot import texts as t\n"
                           "    return x, t\n"
                           "def g(monkey):\n    import importlib\n"
                           "    monkey.setattr('awgbot.bot.texts.NAME', 1)\n"
                           "    return importlib.import_module('awgbot.bot.handlers.x')\n",
        awgbot__domain__b="from awgbot.bot import texts\n")
    assert sorted(arrows(runtime_bot(trees))) == [
        "awgbot/runtime/a.py → awgbot.bot.handlers.x (лениво)",
        "awgbot/runtime/a.py → awgbot.bot.texts (лениво)",
        "awgbot/runtime/a.py → awgbot.bot.texts (при импорте)",
        "awgbot/runtime/a.py → awgbot.bot.texts.NAME (строкой)"]


def test_the_guard_sees_planted_reaches_for_the_database_in_adapters():
    trees = planted(
        awgbot__domain__services__agentports_x="def base(services):\n    return getattr(services, 'db', None)\n"
                                               "class P:\n    def __init__(self, s, db):\n"
                                               "        self._s, self._db = s, db\n"
                                               "    def f(self, db):\n"
                                               "        self._s.db.update_client_fields(1, a=2)\n"
                                               "        d = self._s.db\n"
                                               "        db.set_state('k', '1')\n"
                                               "        return d.get_state('k'), self._s.dbx, db_path(db)\n",
        awgbot__domain__gateway__agentmods="def ports(services):\n    return services.db._kernel\n",
        awgbot__domain__gateway__agentwire="def build(services):\n    return services.agent\n",
        awgbot__domain__services__clients="def f(self):\n    return self.db.get_client(1)\n",
        awgbot__agent__x__agentports_y="def f(self):\n    return self.db.get_client(1)\n")
    assert sorted(str(p) for p in adapter_db(trees)) == [
        "awgbot/domain/gateway/agentmods.py:2 services.db",
        "awgbot/domain/services/agentports_x.py:2 getattr(…, 'db')",
        "awgbot/domain/services/agentports_x.py:5 self._db",
        "awgbot/domain/services/agentports_x.py:7 self._s.db",
        "awgbot/domain/services/agentports_x.py:8 self._s.db",
        "awgbot/domain/services/agentports_x.py:9 db.set_state"]


def test_the_guard_sees_planted_imports_past_the_module_in_gateway_adapters():
    trees = planted(
        awgbot__agent__gw__host___ports="", awgbot__agent__gw__host__api="", awgbot__agent__gw__cfg__store="",
        awgbot__domain__gateway__agentports_h="from awgbot.agent.gw.host import api\n"
                                              "from awgbot.agent.kernel.clock import Clock\n"
                                              "def conf():\n    from awgbot.agent.gw.host._ports import Conf\n"
                                              "    import sqlite3\n    return Conf, sqlite3\n",
        awgbot__domain__gateway__agentwire="from awgbot.agent.gw.cfg import store\n",
        awgbot__domain__gateway__link="from awgbot.agent.gw.cfg import store\n",
        awgbot__domain__services__agentports_s="from awgbot.agent.gw.cfg import store\n")
    assert sorted(arrows(gw_adapter_imports(trees))) == [
        "awgbot/domain/gateway/agentports_h.py → awgbot.agent.gw.host._ports",
        "awgbot/domain/gateway/agentports_h.py → sqlite3",
        "awgbot/domain/gateway/agentwire.py → awgbot.agent.gw.cfg.store"]


def test_the_per_file_list_tells_growth_from_slack(tmp_path, monkeypatch):
    """Перечень «файл число»: прибавилось место или файл — рост с названным файлом и строками;
    убавилось — «опусти потолок»; файл ушёл — «сними строку»."""
    import tests.archkit as kit
    monkeypatch.setattr(kit, "ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("# пояснение\nawgbot/a.py 2\nawgbot/b.py 1\nawgbot/c.py 3\n", encoding="utf-8")
    places = [Place("awgbot/a.py", 5, "x"), Place("awgbot/a.py", 9, "x"), Place("awgbot/a.py", 7, "x"),
              Place("awgbot/c.py", 1, "x"), Place("awgbot/d.py", 4, "x")]
    grown, slack = counted_list_problems(places, path)
    assert grown.splitlines() == ["  awgbot/a.py: стало 3 при потолке 2 — новое место среди строк 5, 7, 9",
                                  "  awgbot/d.py: стало 1 при потолке 0 — новое место среди строк 4"]
    assert slack.splitlines() == ["  awgbot/b.py: больше не находится — сними строку из list.txt",
                                  "  awgbot/c.py: стало меньше — опусти потолок до 1 (записано 3) в list.txt"]
    same = [Place("awgbot/a.py", 1, "x")] * 2 + [Place("awgbot/b.py", 1, "x")] + [Place("awgbot/c.py", 1, "x")] * 3
    assert counted_list_problems(same, path) == ("", "")
