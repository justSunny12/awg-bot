"""Сторож «тонких» файлов бота: переведённый на клиента агента файл к прежнему слою не ходит.

Бот переходит на агента по файлам: переведённый обработчик берёт `agent` (клиент агента), остальные —
пока прежние `services`. Перечень переведённых — `tests/fixtures/thin_bot_files.txt`. В файле из
перечня:
- нет прежнего слоя: имени `services`, `svc`, `srv` — ни именем, ни параметром, ни атрибутом, ни
  ключом (`data["services"]`, `getattr(x, "services")`);
- нет базы: имени `db`, импорта `sqlite3`;
- из awgbot импортируются только proto, common, render, bot и договоры агента
  (`awgbot.agent.<модуль>.api` / `.model`) — в том числе внутри функций и по имени модуля строкой.

Перечень только растёт: каждая его строка — существующий файл бота (снять строку можно, только удалив
файл), строки по порядку и без повторов; весь пакет клиента агента — в перечне. Сторож падает на
подложенном нарушении каждого вида.

Цена ошибки: файл, «переведённый» наполовину, держит прежний слой живым там, где его уже не ищут, —
последняя порция снимает `services` с диспетчера, и обработчик падает у людей на первом нажатии.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.archkit import data_lines, imports, is_agent_contract

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / "tests" / "fixtures" / "thin_bot_files.txt"
LEGACY = frozenset({"services", "svc", "srv"})
BASE = frozenset({"db"})
PARTS = frozenset({"proto", "common", "render", "bot"})
SQLITE = frozenset({"sqlite3", "_sqlite3"})


def thin_problems(path: Path, src: str | None = None) -> list[str]:
    """«строка: что не так» каждого обращения файла бота мимо агента."""
    text = path.read_text(encoding="utf-8") if src is None else src
    out: list[str] = []
    banned = LEGACY | BASE
    for node in ast.walk(ast.parse(text)):
        name = None
        if isinstance(node, ast.Name):
            name = node.id
        elif isinstance(node, ast.arg):
            name = node.arg
        elif isinstance(node, ast.Attribute):
            name = node.attr
        elif isinstance(node, ast.keyword):
            name = node.arg
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            name = node.value
        if name in banned:
            what = "база" if name in BASE else "прежний слой"
            out.append(f"{getattr(node, 'lineno', 0)}: {name} — {what}")
    for imp in imports(path, text):
        bits = imp.target.split(".")
        if bits[0] in SQLITE:
            out.append(f"{imp.line}: {imp.target} — база")
        elif bits[0] == "awgbot" and not (len(bits) > 1 and bits[1] in PARTS) and not is_agent_contract(imp.target):
            out.append(f"{imp.line}: {imp.target} — не proto, common, render, bot и не договор агента")
    return out


def _listed() -> list[str]:
    return data_lines(LIST)


# ── перечень ────────────────────────────────────────────────────────────────

def test_the_list_names_existing_bot_files_in_order_once():
    listed = _listed()
    assert listed, "перечень пуст"
    assert listed == sorted(set(listed)), "строки перечня — по порядку и без повторов"
    for line in listed:
        assert line.startswith("awgbot/bot/") and line.endswith(".py"), line
        assert (ROOT / line).is_file(), f"{line}: файла нет — строку снимают только вместе с файлом"


def test_the_whole_agent_client_package_is_thin():
    package = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "awgbot" / "bot" / "agent").rglob("*.py"))
    assert set(package) <= set(_listed()), sorted(set(package) - set(_listed()))


@pytest.mark.parametrize("line", _listed())
def test_a_thin_file_goes_only_to_the_agent(line):
    assert thin_problems(ROOT / line) == []


# ── подложенные нарушения ───────────────────────────────────────────────────

PROBE = ROOT / "awgbot" / "bot" / "agent" / "_probe.py"


@pytest.mark.parametrize("src", [
    "async def h(message, services):\n    pass\n",
    "async def h(message, agent):\n    return svc.client_info_data(1)\n",
    "def h(data):\n    return data['services']\n",
    "def h(x):\n    return getattr(x, 'srv')\n",
    "def h(x):\n    return x.services.db\n",
    "def h(x):\n    return f(db=x)\n",
    "def h():\n    import sqlite3\n    return sqlite3\n",
    "from awgbot.domain.services import Services\n",
    "from awgbot.infra.db import Database\n",
    "def h():\n    from awgbot.runtime import pollctl\n    return pollctl\n",
    "from awgbot.agent import serve\n",
    "from awgbot.agent.devices import ops\n",
    "from awgbot.agent.devices.store import Store\n",
    "import awgbot.util.timeutil\n",
    "import importlib\nm = importlib.import_module('awgbot.domain.services')\n",
])
def test_the_guard_catches_each_kind_of_violation(src):
    assert thin_problems(PROBE, src), src


def test_a_clean_file_passes():
    src = ("from awgbot.agent.devices import api as devices_api\n"
           "from awgbot.agent.devices.model import Device\n"
           "from awgbot.proto.client import Call\n"
           "from awgbot.common import log\n"
           "from awgbot.bot.agent import AgentClient\n"
           "async def h(message, agent):\n"
           "    \"\"\"services и db в тексте — не обращения.\"\"\"\n"
           "    return await agent.devices.get(1)\n")
    assert thin_problems(PROBE, src) == []
