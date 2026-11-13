"""Сторожа-потолки бота: «тонкий» файл остаётся тонким не только по своим импортам.

Сторож тонких файлов смотрит в сам файл: нет `services`, нет базы, нет импортов прежнего слоя.
Правило области и прежний слой приходят в тонкий файл иначе — пять счётов:

- прямая отправка третьим лицам из тонкого файла: вызов `notify_one` / `send_notifications`.
  Кому и что сказать о действии, решает агент событием; обработчик, который рассылает сам,
  держит это правило у себя — мимо очереди, без срока и без записи «доставлено»;
- тонкий файл импортирует НЕтонкий модуль `awgbot/bot/**`, в котором есть обращение к прежнему
  слою (`services.<имя>`, `bridge.get("services")` / `bridge["services"]`, импорт
  `awgbot.domain|infra|runtime|util`). Такой модуль — мост: тонкий файл ходит к прежнему слою
  его руками. Закрытый перечень пар «тонкий → мост» — `tests/fixtures/arch_down_thin_bridges.txt`
  (прямой импорт; что мост тянет дальше, не раскрывается);
- настройки установки в тонком файле: импорт `awgbot.common.settings` и вызовы `settings.get*`.
  Значение настройки — решение агента; бот, читающий его сам, решает по своему чтению файла;
- `bridge.get("services")` во всём боте — вход в прежний слой мимо параметра обработчика;
- импорт пакета агента мимо `api`/`model` во всём `awgbot/bot/**` (у файлов клиента агента
  `awgbot/bot/agent/**` исключений тоже нет). Закрытый перечень «файл → что» —
  `tests/fixtures/arch_down_bot_agent_internals.txt`.

Цена ошибки: последняя порция снимает прежний слой с диспетчера — и «переведённые» экраны
падают у людей через мост, о котором перечень тонких молчал; правило, оставшееся в боте,
расходится с тем же правилом агента (терминал и второй бот отвечают иначе). Всё только убывает.
"""
from __future__ import annotations

import ast
from typing import Mapping

import pytest

from tests.archkit import (ROOT, Place, _call_name, closed_list_problems, data_lines, is_agent_contract, last_name,
                           planted, product_trees, total_problems, tree_imports)

pytestmark = pytest.mark.unit

BOT = "awgbot/bot/"
THIN_LIST = ROOT / "tests" / "fixtures" / "thin_bot_files.txt"
BRIDGES_LIST = ROOT / "tests" / "fixtures" / "arch_down_thin_bridges.txt"
INTERNALS_LIST = ROOT / "tests" / "fixtures" / "arch_down_bot_agent_internals.txt"
LEGACY = frozenset({"domain", "infra", "runtime", "util"})
SENDERS = frozenset({"notify_one", "send_notifications"})

THIN_SENDS = 6                                          # прямых отправок в тонких файлах — только вниз
THIN_SETTINGS = 5                                       # импортов и чтений настроек в тонких файлах — только вниз
BRIDGE_SERVICES = 9                                     # `bridge.get("services")` во всём боте — только вниз
BRIDGES_CEILING = 183                                   # пар «тонкий → мост» — только вниз
INTERNALS_CEILING = 18                                  # импортов агента мимо договора — только вниз


def _thin() -> frozenset[str]:
    return frozenset(data_lines(THIN_LIST))


def thin_sends(trees: Mapping[str, ast.Module], thin: frozenset[str]) -> list[Place]:
    """Вызовы `notify_one` / `send_notifications` в тонких файлах."""
    return [Place(rel, node.lineno, _call_name(node)) for rel in sorted(thin) if rel in trees
            for node in ast.walk(trees[rel]) if isinstance(node, ast.Call) and _call_name(node) in SENDERS]


def thin_settings(trees: Mapping[str, ast.Module], thin: frozenset[str]) -> list[Place]:
    """Импорты `awgbot.common.settings` и вызовы `settings.get*` в тонких файлах."""
    out = []
    for rel in sorted(thin):
        if rel not in trees:
            continue
        out += [Place(rel, imp.line, "импорт awgbot.common.settings") for imp in tree_imports(rel, trees[rel], trees)
                if imp.target == "awgbot.common.settings" or imp.target.startswith("awgbot.common.settings.")]
        for node in ast.walk(trees[rel]):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr.startswith("get")
                    and last_name(node.func.value) == "settings"):
                out.append(Place(rel, node.lineno, f"settings.{node.func.attr}"))
    return out


def _services_key(node: ast.AST, receivers: frozenset[str] | None) -> bool:
    """`<приёмник>.get("services")` или `<приёмник>["services"]`; `receivers=None` — любой приёмник."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
        key, recv = node.args[0], node.func.value
    elif isinstance(node, ast.Subscript):
        key, recv = node.slice, node.value
    else:
        return False
    return (isinstance(key, ast.Constant) and key.value == "services"
            and (receivers is None or last_name(recv) in receivers))


def bridge_services(trees: Mapping[str, ast.Module]) -> list[Place]:
    """`bridge.get("services")` и `bridge["services"]` в файлах бота."""
    return [Place(rel, node.lineno, ast.unparse(node)) for rel, tree in trees.items() if rel.startswith(BOT)
            for node in ast.walk(tree) if _services_key(node, frozenset({"bridge"}))]


def legacy_touch(rel: str, trees: Mapping[str, ast.Module]) -> str | None:
    """Чем файл бота обращается к прежнему слою; `None` — ничем."""
    tree = trees[rel]
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "services":
            return f"services.{node.attr}"
        if _services_key(node, frozenset({"bridge"})):
            return 'bridge.get("services")'
    for imp in tree_imports(rel, tree, trees):
        bits = imp.target.split(".")
        if bits[0] == "awgbot" and len(bits) > 1 and bits[1] in LEGACY:
            return imp.target
    return None


def _file_of(trees: Mapping[str, ast.Module], target: str) -> str | None:
    bits = target.split(".")
    while bits:
        base = "/".join(bits)
        for cand in (f"{base}.py", f"{base}/__init__.py"):
            if cand in trees:
                return cand
        bits.pop()
    return None


def thin_bridges(trees: Mapping[str, ast.Module], thin: frozenset[str]) -> list[Place]:
    """Импорты тонким файлом нетонкого модуля бота с обращением к прежнему слою; «что» — файл моста."""
    bridges = {rel for rel in trees
               if rel.startswith(BOT) and rel not in thin and legacy_touch(rel, trees) is not None}
    out = []
    for rel in sorted(thin):
        if rel not in trees:
            continue
        for imp in tree_imports(rel, trees[rel], trees):
            target = _file_of(trees, imp.target) if imp.target.startswith("awgbot.bot") else None
            if target in bridges:
                out.append(Place(rel, imp.line, str(target)))
    return out


def agent_internals(trees: Mapping[str, ast.Module]) -> list[Place]:
    """Импорты `awgbot.agent…` мимо договора (`api`/`model` модуля) в файлах бота."""
    return [Place(rel, imp.line, imp.target) for rel, tree in trees.items() if rel.startswith(BOT)
            for imp in tree_imports(rel, tree, trees)
            if (imp.target == "awgbot.agent" or imp.target.startswith("awgbot.agent."))
            and not is_agent_contract(imp.target)]


def arrows(places: list[Place]) -> set[str]:
    return {f"{p.file} → {p.what}" for p in places}


# ── потолки ─────────────────────────────────────────────────────────────────

def test_direct_sends_from_thin_files_only_go_down():
    grown, slack = total_problems(thin_sends(product_trees(), _thin()), THIN_SENDS)
    assert not grown, ("тонкий файл рассылает сам — кому и что сказать о действии, решает агент событием:\n" + grown)
    assert not slack, slack


def test_settings_read_by_thin_files_only_go_down():
    grown, slack = total_problems(thin_settings(product_trees(), _thin()), THIN_SETTINGS)
    assert not grown, ("тонкий файл читает настройки установки сам — значение отдаёт агент чтением "
                       "своего договора:\n" + grown)
    assert not slack, slack


def test_the_bridge_to_the_legacy_services_only_goes_down():
    grown, slack = total_problems(bridge_services(product_trees()), BRIDGE_SERVICES)
    assert not grown, ('`bridge.get("services")` — вход в прежний слой мимо параметра обработчика; новое берёт '
                       "клиента агента:\n" + grown)
    assert not slack, slack


def test_thin_files_importing_a_bridge_to_the_legacy_layer_are_a_closed_list():
    grown, gone = closed_list_problems(arrows(thin_bridges(product_trees(), _thin())), BRIDGES_LIST, BRIDGES_CEILING)
    assert not grown, ("тонкий файл импортирует нетонкий модуль бота, который ходит к прежнему слою, — "
                       "переведи нужное на клиента агента или вынеси в тонкий модуль («тонкий → мост»):\n" + grown)
    assert not gone, gone


def test_bot_imports_of_agent_internals_are_a_closed_list():
    grown, gone = closed_list_problems(arrows(agent_internals(product_trees())), INTERNALS_LIST, INTERNALS_CEILING)
    assert not grown, ("бот берёт у агента не договор — боту от агента только `api` и `model` модуля "
                       "(«файл → что»):\n" + grown)
    assert not gone, gone


# ── сторож видит подложенное ────────────────────────────────────────────────

THIN = frozenset({"awgbot/bot/handlers/a.py", "awgbot/bot/handlers/b.py"})


def test_the_guard_sees_planted_direct_sends_and_settings_in_thin_files():
    trees = planted(
        awgbot__bot__handlers__a="from awgbot.common import settings\nfrom awgbot.bot.notifier import notify_one\n"
                                 "async def h(message, agent):\n    await notify_one(message.bot, 1, 'x')\n"
                                 "    await notifier.send_notifications(message.bot, [])\n"
                                 "    if settings.get_bool('x'):\n        return settings.get('y')\n"
                                 "    return settings.set_value('x', 1)\n",
        awgbot__bot__handlers__b="from awgbot.common.settings import get_int\n",
        awgbot__common__settings="",
        awgbot__bot__handlers__fat="from awgbot.common import settings\n"
                                   "async def h(m):\n    await notify_one(m.bot, settings.get_int('x'), 'x')\n")
    assert sorted((p.line, p.what) for p in thin_sends(trees, THIN)) == [(4, "notify_one"), (5, "send_notifications")]
    assert sorted((p.file[-4:], p.line, p.what) for p in thin_settings(trees, THIN)) == [
        ("a.py", 1, "импорт awgbot.common.settings"), ("a.py", 6, "settings.get_bool"), ("a.py", 7, "settings.get"),
        ("b.py", 1, "импорт awgbot.common.settings")]


def test_a_thin_file_that_only_asks_the_agent_is_clean():
    trees = planted(awgbot__bot__handlers__a="from awgbot.common import log\nfrom awgbot.bot.texts import plain\n"
                                             "from awgbot.agent.devices.model import Device\n"
                                             "async def h(message, agent):\n    row = {'services': 1}\n"
                                             "    return await agent.devices.get(row.get('services'))\n",
                    awgbot__bot__texts__plain="def say(x):\n    return str(x)\n")
    assert thin_sends(trees, THIN) == [] and thin_settings(trees, THIN) == []
    assert bridge_services(trees) == [] and thin_bridges(trees, THIN) == [] and agent_internals(trees) == []


def test_the_guard_sees_planted_bridges_of_every_kind():
    trees = planted(
        awgbot__bot__handlers__a="from awgbot.bot.screens import viabridge, viaimport, clean\n"
                                 "from awgbot.bot.screens.viaattr import render\n"
                                 "from awgbot.bot.handlers import b\n",
        awgbot__bot__handlers__b="from awgbot.bot import bridge\n",
        awgbot__bot__bridge="def get(name):\n    return None\n",
        awgbot__bot__screens__viabridge="from awgbot.bot import bridge\n"
                                        "def f():\n    return bridge.get('services').db\n",
        awgbot__bot__screens__viaimport="def f():\n    from awgbot.domain.services import Services\n    return Services\n",
        awgbot__bot__screens__viaattr="def render(services):\n    return services.client_info(1)\n",
        awgbot__bot__screens__clean="def f(state):\n    return state.get('services'), state['services']\n",
        awgbot__bot__screens__lonely="def f():\n    return bridge['services']\n")
    assert legacy_touch("awgbot/bot/screens/clean.py", trees) is None
    assert sorted(arrows(thin_bridges(trees, THIN))) == [
        "awgbot/bot/handlers/a.py → awgbot/bot/screens/viaattr.py",
        "awgbot/bot/handlers/a.py → awgbot/bot/screens/viabridge.py",
        "awgbot/bot/handlers/a.py → awgbot/bot/screens/viaimport.py"], "мост, которого тонкие не берут, — не пара"
    assert sorted((p.file.rpartition("/")[2], p.line) for p in bridge_services(trees)) == [("lonely.py", 2),
                                                                                           ("viabridge.py", 3)]


def test_the_guard_sees_planted_imports_of_agent_internals():
    trees = planted(awgbot__bot__texts__a="from awgbot.agent import enums\nfrom awgbot.agent.blocks import BITS\n"
                                          "from awgbot.agent.devices.ops import Devices\n"
                                          "from awgbot.agent.devices.api import Api\n"
                                          "from awgbot.agent.slots.link.model import Link\n"
                                          "from awgbot.bot.agent import AgentClient\n",
                    awgbot__agent__enums="", awgbot__agent__devices__ops="", awgbot__agent__devices__api="",
                    awgbot__domain__b="from awgbot.agent.devices.ops import Devices\n")
    assert sorted(arrows(agent_internals(trees))) == [
        "awgbot/bot/texts/a.py → awgbot.agent.blocks",
        "awgbot/bot/texts/a.py → awgbot.agent.devices.ops",
        "awgbot/bot/texts/a.py → awgbot.agent.enums"]
