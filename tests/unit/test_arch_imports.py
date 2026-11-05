"""Сторож направления импортов между частями.

Части говорят друг с другом только по проводу: `proto` — сам провод и словарь
типов, `common` — помощники без состояния, `render` — тексты событий; `core`
(хост, root), `agent` (данные и логика) и `bot` (Telegram) друг друга не
импортируют. Правила:

    proto  → proto, common            и стандартная библиотека, ничего стороннего
    common → common                   и стандартная библиотека, yaml / ruamel
    render → proto, common, render
    core   → proto, common, core      и стандартная библиотека, ничего стороннего
    agent  → proto, common, render, agent
    bot    → proto, common, render, bot и договоры модулей агента
             (`agent.<модуль>….api` / `….model`, не `kernel`, не `_…`)
    aiogram — только в bot

В счёт идут ленивые импорты внутри функций, относительные и строковые
(`importlib.import_module("…", "пакет")`, `__import__("…")`, позиционно и по
имени). В модулях, которых не было на начало переезда, динамический импорт и
исполнение кода (`import_module` не литералом, `eval`/`exec`, `runpy`,
загрузка по пути, запись в `sys.modules`) запрещены: такой импорт сторож не
прочтёт. Прежние пакеты (domain, infra, runtime, util) сами не ограничиваются —
они уходят переездом, но новые части не вправе тянуть их.

Что нарушает правила сегодня, записано в tests/fixtures/arch_imports_legacy.txt.
Список только убывает: его длина — потолок `CEILING` ниже, а источник строки —
только модуль из перечня на начало переезда (tests/fixtures/arch_modules_at_start.txt).

Договор модуля агента (`agent/**/api.py`, `model.py`) при импорте тянет только
стандартную библиотеку, `proto`, `common` и чужие договоры — его импортирует
бот, и база, aiogram или ядро агента не должны оказаться в его процессе.

Цена ошибки: импорт агента из core затянет в процесс root всю логику с её
зависимостями — то, ради чего root отделён, теряется молча; ленивый импорт
aiogram вне бота роняет шлюз без адаптера в момент вызова, а не на старте;
строка, дописанная в список «на время», становится разрешением навсегда.
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.archkit import (PKG, ROOT, START, breaks, contract_imports, data_lines, dynamic_tricks, imports,
                           module_name, part_of, pin_problem, RULES, start_modules)

pytestmark = pytest.mark.unit

LEGACY = ROOT / "tests" / "fixtures" / "arch_imports_legacy.txt"
# Строк в списке наследия ровно столько. Число только уменьшается: переехал импорт —
# убери строку и уменьши потолок на столько же.
CEILING = 262
# Снимок списка на начало ветки: список — всегда его подмножество; сам снимок закреплён.
LEGACY_START = ROOT / "tests" / "fixtures" / "arch_imports_legacy_start.txt"
LEGACY_START_PIN = ("dbcb7e77fb2cd2a6586eeb59515f11f15d8550f52c7f3d9048c783625cce9eb9", 264)
START_PIN = ("49ab1409b5daecd138b18a17e6ae43f24508e0842ee4b99dd5bf0b0de3508fd5", 657)


def _sources() -> list[Path]:
    return [p for p in sorted(PKG.rglob("*.py")) if "__pycache__" not in p.parts]


def _violations() -> dict[str, list[str]]:
    """{«источник -> цель»: [«файл:строка (почему)», …]} по всему пакету."""
    out: dict[str, list[str]] = {}
    for path in _sources():
        mod = module_name(path)
        for imp in imports(path):
            why = breaks(mod, imp.target)
            if why is not None:
                out.setdefault(f"{mod} -> {imp.target}", []).append(
                    f"{path.relative_to(ROOT)}:{imp.line} ({why})")
    return out


def _legacy_lines() -> list[str]:
    return [ln for ln in LEGACY.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")]


def ceiling_problem(count: int, ceiling: int) -> str | None:
    if count > ceiling:
        return (f"в списке наследия {count} строк при потолке {ceiling}: список только убывает — "
                "новое нарушение исправляется в коде")
    if count < ceiling:
        return f"в списке наследия {count} строк — уменьши потолок до {count}"
    return None


def newcomers(lines: list[str], start: frozenset[str]) -> list[str]:
    """Строки, чей источник — модуль, которого не было на начало переезда."""
    return [ln for ln in lines if ln.split(" -> ")[0] not in start]


def test_no_import_breaks_the_direction_outside_the_legacy_list():
    """Нового нарушения нет: каждое сегодняшнее — строкой в списке наследия."""
    legacy = set(_legacy_lines())
    fresh = {k: v for k, v in _violations().items() if k not in legacy}
    assert not fresh, (
        "импорт против направления частей — разведи через провод (proto) или перенеси "
        "общее в common; в список наследия новые нарушения не дописываются:\n"
        + "\n".join(f"{k}\n    {'; '.join(v)}" for k, v in sorted(fresh.items())))


def test_every_legacy_line_still_matches_an_import():
    """Список только убывает: переехавший импорт уносит свою строку, иначе
    строка потом прикроет такое же нарушение, вернувшееся обратно."""
    stale = sorted(set(_legacy_lines()) - set(_violations()))
    assert not stale, (
        "этих импортов больше нет — убери строки из tests/fixtures/arch_imports_legacy.txt:\n"
        + "\n".join(stale))


def test_the_legacy_list_is_sorted_unique_and_well_formed():
    """Строки «модуль -> модуль», без повторов и по порядку: дифф списка — ровно
    то, что переехало, без перестановок."""
    lines = _legacy_lines()
    bad = [ln for ln in lines if len(ln.split(" -> ")) != 2 or not ln.startswith("awgbot.")]
    assert not bad, f"строки не по форме «awgbot.источник -> цель»: {bad}"
    assert len(set(lines)) == len(lines), "повтор в списке наследия импортов"
    assert lines == sorted(lines), "список наследия импортов не отсортирован — отсортируй (sort)"


def test_the_legacy_list_is_exactly_at_its_ceiling():
    """Потолок не даёт дописать строку молча, а равенство — накопить запас:
    после переезда потолок опускается тем же коммитом."""
    problem = ceiling_problem(len(_legacy_lines()), CEILING)
    assert problem is None, problem


def test_only_modules_that_existed_before_the_move_have_legacy_lines():
    """Новый модуль — в любой части, в том числе в bot и common, — начинает
    чистым: строка наследия ему не положена."""
    hidden = newcomers(_legacy_lines(), start_modules())
    assert not hidden, (
        "источник строки — модуль, которого не было на начало переезда: нарушение исправляется "
        "в коде, а не записывается в список:\n" + "\n".join(hidden))


def outside_snapshot(lines: list[str], snapshot: list[str]) -> list[str]:
    return [ln for ln in lines if ln not in set(snapshot)]


@pytest.mark.parametrize("path, pin", [(START, START_PIN), (LEGACY_START, LEGACY_START_PIN)],
                         ids=["modules_at_start", "imports_legacy_start"])
def test_the_start_snapshots_are_pinned(path, pin):
    """Снимки на начало ветки не дописываются: иначе «новый» модуль или новая
    строка наследия проходят правкой снимка, а не кода."""
    problem = pin_problem(path, *pin)
    assert problem is None, problem


def test_the_legacy_list_is_a_subset_of_its_start_snapshot():
    """Строка, которой не было на начало ветки, — новое нарушение, даже если
    взамен убрана другая и длина в пределах потолка."""
    extra = outside_snapshot(_legacy_lines(), data_lines(LEGACY_START))
    assert not extra, ("в списке наследия строки, которых нет в снимке на начало ветки, — "
                       "нарушение исправляется в коде:\n" + "\n".join(extra))


def test_the_snapshot_guards_catch_a_swapped_line_and_an_edited_snapshot(tmp_path):
    """Сторож сторожа: подмена строки при той же длине и правка снимка ловятся."""
    snap = data_lines(LEGACY_START)
    swapped = snap[1:] + ["awgbot.bot.handlers.admin -> awgbot.infra.zzz"]
    assert outside_snapshot(swapped, snap) == ["awgbot.bot.handlers.admin -> awgbot.infra.zzz"]
    assert outside_snapshot(snap[:-5], snap) == []
    copy = tmp_path / "copy.txt"
    text = LEGACY_START.read_text(encoding="utf-8")
    copy.write_text(text, encoding="utf-8")
    assert pin_problem(copy, *LEGACY_START_PIN) is None
    copy.write_text(text + "awgbot.bot.zz -> awgbot.infra.db\n", encoding="utf-8")
    assert "не меняется" in (pin_problem(copy, *LEGACY_START_PIN) or "")
    copy.write_text(text.replace("awgbot.bot", "awgbot.bat", 1), encoding="utf-8")
    assert pin_problem(copy, *LEGACY_START_PIN) is not None, "та же длина, другое содержимое"


def test_the_list_guards_catch_padding_and_newcomers():
    """Сторож сторожа: строка сверх потолка, строка нового модуля и запас под
    потолком — каждое ловится."""
    assert ceiling_problem(263, 262) is not None
    assert "уменьши потолок до 261" in (ceiling_problem(261, 262) or "")
    assert ceiling_problem(262, 262) is None
    start = start_modules()
    lines = ["awgbot.bot.screens.devices -> awgbot.domain.services",
             "awgbot.agent.devices.api -> awgbot.infra.db",
             "awgbot.common.newhelper -> awgbot.infra.db",
             "awgbot.bot.handlers.admin -> awgbot.domain.services"]
    assert newcomers(lines, start) == lines[:3], newcomers(lines, start)


def test_the_start_list_is_the_old_tree_with_the_stage_one_moves():
    """Перечень на начало — снятый, а не дописываемый: новых частей в нём нет,
    переехавшие модули стоят под новыми именами."""
    text = START.read_text(encoding="utf-8")
    mods = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    assert mods == sorted(set(mods)), "перечень на начало не отсортирован или с повтором"
    start = frozenset(mods)
    assert {"awgbot.common.config", "awgbot.common.settings", "awgbot.common.compat", "awgbot.common.clock",
            "awgbot.agent.models", "awgbot.agent.enums", "awgbot.agent.blocks",
            "awgbot.agent.access_cache", "awgbot.bot.handlers.admin"} <= start
    new = [m for m in start if m.split(".")[1:2] in (["proto"], ["render"], ["core"])
           or m in ("awgbot.agent", "awgbot.common", "awgbot.common.log", "awgbot.common.timeouts",
                    "awgbot.common.version")]
    assert not new, f"в перечне на начало новые модули: {sorted(new)} — перечень не дописывается"


# ── динамические приёмы в новых модулях ────────────────────────────────────

def _new_structured() -> list[Path]:
    start = start_modules()
    return [p for p in _sources() if part_of(module_name(p)) in RULES and module_name(p) not in start]


def test_new_modules_use_no_dynamic_imports_or_code_execution():
    """Динамический импорт не прочесть разбором — им обходится любое правило
    направления; в новых модулях его нет вовсе."""
    bad = [f"{p.relative_to(ROOT)}:{hit}" for p in _new_structured() for hit in dynamic_tricks(p)]
    assert not bad, ("динамический импорт в новой части запрещён — импортируй модуль явно:\n"
                     + "\n".join(bad))
    assert any(module_name(p).startswith("awgbot.proto.") for p in _new_structured()), (
        "проверке нечего сторожить: новых модулей не нашлось")


def test_the_dynamic_scan_sees_every_trick():
    """Сторож сторожа: каждый приём ловится, литеральный импорт и `ast.literal_eval` — нет."""
    probe = PKG / "agent" / "probe.py"
    src = textwrap.dedent("""
        import importlib, importlib.util, runpy, sys, ast
        mod = "awgbot.infra.db"
        importlib.import_module(mod)
        importlib.import_module("awgbot." + "infra")
        importlib.import_module(f"awgbot.{mod}")
        importlib.import_module(".store", package=mod)
        __import__(name=mod)
        eval("1 + 1")
        exec("import awgbot.infra.db")
        runpy.run_module("awgbot.infra.db")
        runpy.run_path("/tmp/x.py")
        importlib.util.spec_from_file_location("x", "/tmp/x.py")
        sys.modules["awgbot.fake"] = object()
        importlib.import_module("awgbot.proto.types")
        importlib.import_module(".store", "awgbot.agent.devices")
        ast.literal_eval("1")
    """)
    hits = dynamic_tricks(probe, src)
    assert sorted(int(h.split(":")[0]) for h in hits) == list(range(4, 15)), hits


@pytest.mark.parametrize("line", [
    "from importlib import import_module as load",
    "from builtins import __import__",
    "from builtins import exec as run",
    "load = importlib.import_module",
    "self.load = __import__",
    "run = eval",
    "getattr(importlib, 'import_' + 'module')('awgbot.infra.db')",
    "getattr(builtins, 'ex' + 'ec')('1')",
    "pkgutil.resolve_name('awgbot.infra.db:Database')",
    "from pkgutil import resolve_name",
    "pydoc.locate('awgbot.infra.db')",
    "from pydoc import locate",
    "builtins.exec('1')",
    "builtins.eval('1')",
    "builtins.__import__('awgbot.infra.db')",
    "run = builtins.exec",
    "sys.modules.update({'x': object()})",
    "sys.modules.setdefault('x', object())",
    "sys.modules.__setitem__('x', object())",
])
def test_the_dynamic_scan_sees_each_disguised_trick(line):
    """Сторож сторожа: импорт и исполнение под чужим именем, через getattr,
    builtins, pkgutil, pydoc и запись в sys.modules методом — каждое ловится."""
    hits = dynamic_tricks(PKG / "agent" / "probe.py", line + "\n")
    assert hits, f"не пойман приём: {line}"


@pytest.mark.parametrize("line", [
    "from importlib import import_module",
    "import importlib as il\nil.import_module('awgbot.proto.types')",
    "getattr(obj, 'name')",
    "x = sys.modules.get('awgbot.proto')",
    "from pkgutil import iter_modules",
    "value = ast.literal_eval('1')",
])
def test_the_dynamic_scan_spares_plain_code(line):
    assert dynamic_tricks(PKG / "agent" / "probe.py", line + "\n") == [], line


def test_the_scan_sees_lazy_relative_type_checking_and_string_imports():
    """Сторож сторожа: ленивый, относительный, под TYPE_CHECKING и строковый
    импорт находятся; упоминание в строке-докстринге и пакет с похожим именем —
    нет."""
    probe = PKG / "proto" / "probe.py"
    src = ('"""Раньше бралось из awgbot.domain.services."""\n'
           "from typing import TYPE_CHECKING\n"
           "if TYPE_CHECKING:\n    from awgbot.infra.db import Database\n"
           "def f():\n    from awgbot.domain import notices\n    return notices\n"
           "def g():\n    from ..runtime import pollctl\n    return pollctl\n"
           "def h():\n    import importlib\n    return importlib.import_module('awgbot.util.timeutil')\n"
           "def k():\n    return __import__('aiogram')\n"
           "def m():\n    from . import codec\n    from awgbot.botany import leaf\n    return codec, leaf\n")
    found = [i.target for i in imports(probe, src)]
    assert "awgbot.infra.db" in found, found
    assert "awgbot.domain.notices" in found, found
    assert "awgbot.runtime.pollctl" in found, "относительный «..runtime» разрешается от пакета файла"
    assert "awgbot.util.timeutil" in found and "aiogram" in found, found
    assert "awgbot.proto.codec" in found, found
    mod = module_name(probe)
    hits = sorted(t for t in found if breaks(mod, t))
    assert hits == ["aiogram", "awgbot.botany", "awgbot.domain.notices", "awgbot.infra.db",
                    "awgbot.runtime.pollctl", "awgbot.util.timeutil"], hits
    assert not any("services" in t for t in found), "докстринг — не импорт"


def test_string_imports_resolve_against_the_named_package():
    """`import_module('.store', 'пакет')` и `package=` разрешаются от названного
    пакета, а не от пакета файла; имя по ключу `name=` — тоже импорт."""
    probe = PKG / "bot" / "screens" / "probe.py"
    src = textwrap.dedent("""
        import importlib
        importlib.import_module('.store', 'awgbot.agent.devices')
        importlib.import_module('..kernel.db', package='awgbot.agent.devices')
        importlib.import_module(name='awgbot.infra.db')
        __import__(name='awgbot.domain.services')
        importlib.import_module('.texts')
    """)
    found = [i.target for i in imports(probe, src)][1:]          # первый — сам importlib
    assert found == ["awgbot.agent.devices.store", "awgbot.agent.kernel.db", "awgbot.infra.db",
                     "awgbot.domain.services", "awgbot.bot.screens.texts"], found
    assert all(breaks(module_name(probe), t) for t in found[:4]), "бот не тянет ни store, ни ядро агента"


@pytest.mark.parametrize("source, target, bad", [
    ("awgbot.proto.frame", "awgbot.common.log", False),
    ("awgbot.proto.frame", "awgbot.render", True),
    ("awgbot.proto.frame", "awgbot.__version__", True),
    ("awgbot.common.version", "awgbot.__version__", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices.api", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices.model", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.slots.cfg.model", False),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices.store", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.models", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.kernel.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.kernel.db.model", True),
    ("awgbot.bot.screens.devices", "awgbot.agent._shared.model", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices._inner.api", True),
    ("awgbot.bot.screens.devices", "awgbot.agent.devices._model", True),
    ("awgbot.render.fmt", "awgbot.agent.devices.model", True),
    ("awgbot.proto.frame", "yaml", True),
    ("awgbot.common.settings", "ruamel.yaml", False),
    ("awgbot.common.settings", "awgbot.proto.types", True),
    ("awgbot.common.config", "requests", True),
    ("awgbot.render", "awgbot.proto.types", False),
    ("awgbot.render.fmt", "awgbot.agent", True),
    ("awgbot.core.fw", "awgbot.agent.models", True),
    ("awgbot.core.fw", "awgbot.agent.devices.api", True),
    ("awgbot.core.fw", "yaml", True),
    ("awgbot.core.fw", "subprocess", False),
    ("awgbot.agent.users", "awgbot.render.fmt", False),
    ("awgbot.agent.users", "awgbot.core", True),
    ("awgbot.agent.users", "awgbot.bot", True),
    ("awgbot.agent.users", "aiogram.types", True),
    ("awgbot.bot.handlers", "aiogram.types", False),
    ("awgbot.bot.handlers", "awgbot.agent", True),
    ("awgbot.bot.handlers", "awgbot.domain.services", True),
    ("awgbot.domain.services", "awgbot.infra.db", False),
    ("awgbot.runtime.main", "aiogram", True),
    # переходные config и settings читают окружение установки при импорте
    ("awgbot.proto.hello", "awgbot.common.config", True),
    ("awgbot.proto.hello", "awgbot.common.settings", True),
    ("awgbot.core.fw", "awgbot.common.config", True),
    ("awgbot.render.fmt", "awgbot.common.settings", True),
    ("awgbot.proto.hello", "awgbot.common.version", False),
    ("awgbot.core.fw", "awgbot.common.clock", False),
    ("awgbot.render.fmt", "awgbot.common.compat", False),
    ("awgbot.agent.users.jobs", "awgbot.common.config", False),
    # чужое хранилище и закрытое
    ("awgbot.agent.users.jobs", "awgbot.agent.devices.store", True),
    ("awgbot.agent.users.jobs", "awgbot.agent.devices.store.rows", True),
    ("awgbot.agent.users.jobs", "awgbot.agent.devices._apply", True),
    ("awgbot.agent.users.jobs", "awgbot.agent.slots.link._wire", True),
    ("awgbot.agent.devices.jobs", "awgbot.agent.devices.store", False),
    ("awgbot.agent.devices.jobs", "awgbot.agent.devices._apply", False),
    ("awgbot.agent.devices.api", "awgbot.agent.users.api", False),
    ("awgbot.agent.devices.api", "awgbot.agent.users.model", False),
    ("awgbot.agent.models", "awgbot.agent.devices.store", False),
    ("awgbot.core.fw.api", "awgbot.core.iface._apply", True),
    ("awgbot.core.fw.api", "awgbot.core.fw._rules", False),
    ("awgbot.bot.screens.devices", "awgbot.bot.store.nav", False),        # bot/store — хранилище всей части
    ("awgbot.bot.screens.devices", "awgbot.bot.screens._parts", False),
    ("awgbot.bot.screens.devices", "awgbot.bot.tg.__init__", False),
])
def test_the_rules_follow_the_table(source, target, bad):
    """Таблица правил — по шапке файла: часть, цель, сторонний пакет, договор агента."""
    assert (breaks(source, target) is not None) is bad, (source, target, breaks(source, target))


# ── договор модуля агента ──────────────────────────────────────────────────

def _agent_contracts() -> list[Path]:
    return [p for name in ("api.py", "model.py") for p in sorted((PKG / "agent").rglob(name))
            if "__pycache__" not in p.parts]


def test_agent_contracts_import_only_stdlib_proto_common_and_other_contracts():
    """Договор при импорте не тянет ни ядро агента, ни store, ни прежние пакеты —
    остальное только под `if TYPE_CHECKING:` или внутри функций."""
    bad = [f"{p.relative_to(ROOT)}:{hit}" for p in _agent_contracts() for hit in contract_imports(p)]
    assert not bad, ("договор модуля агента тянет лишнее при импорте — перенеси импорт в функцию "
                     "или под TYPE_CHECKING:\n" + "\n".join(bad))


_FAKE = {
    "agent/__init__.py": "",
    "agent/kernel/__init__.py": "",
    "agent/kernel/db.py": "import sqlite3\n",
    "agent/users/__init__.py": "",
    "agent/users/model.py": "from dataclasses import dataclass\n\n\n@dataclass(frozen=True)\nclass User:\n    id: int\n",
    "agent/users/store.py": "from awgfake.agent.kernel import db\n",
    "agent/devices/__init__.py": "",
    "agent/devices/api.py": textwrap.dedent("""\
        from __future__ import annotations
        from typing import TYPE_CHECKING
        import json
        from awgfake.agent.users.model import User
        from . import model
        if TYPE_CHECKING:
            from awgfake.agent.kernel.db import sqlite3
        try:
            import zlib
        except ImportError:
            zlib = None


        class Api:
            def get(self) -> User:
                from awgfake.agent.users import store
                return store
        """),
    "agent/devices/model.py": "X = 1\n",
    "agent/devices/bad.py": textwrap.dedent("""\
        import yaml
        from awgfake.agent.users import store
        from ..kernel import db
        if True:
            from awgfake.agent.kernel.db import sqlite3
        class Api:
            import aiogram
        X = __import__('awgfake.agent.users.store')
        from awgfake.common import config
        from awgfake.common.settings import get_bool
        from awgfake.common import log
        def f():
            import sqlite3
        """),
    "common/__init__.py": "",
    "common/config.py": "import os\nADMIN_ID = int(os.environ['ADMIN_ID'])\n",
    "common/settings.py": "",
    "common/log.py": "",
}


@pytest.fixture
def fake_tree(tmp_path):
    for rel, text in _FAKE.items():
        path = tmp_path / "awgfake" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "awgfake" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path


def test_the_contract_scan_allows_the_contract_and_catches_the_rest(fake_tree):
    """Сторож сторожа: договор со стандартной библиотекой, чужой моделью,
    своей моделью, TYPE_CHECKING и ленивым импортом в функции — чист; импорт
    стороннего пакета, store, ядра (в том числе в `if`, в теле класса и
    строкой) — ловится, импорт внутри функции — нет."""
    root = fake_tree
    good = root / "awgfake" / "agent" / "devices" / "api.py"
    assert contract_imports(good, root=root, prefix="awgfake") == []
    bad = root / "awgfake" / "agent" / "devices" / "bad.py"
    hits = [h.split(": ")[1] for h in contract_imports(bad, root=root, prefix="awgfake")]
    assert hits == ["yaml", "awgfake.agent.users.store", "awgfake.agent.kernel.db",
                    "awgfake.agent.kernel.db", "aiogram", "awgfake.agent.users.store",
                    "awgfake.common.config", "awgfake.common.settings"], hits


HEAVY = ("sqlite3", "_sqlite3", "aiogram")


def heavy_after_import(module: str, path: Path, prefix: str = "awgbot") -> list[str]:
    """Что тяжёлого оказалось в `sys.modules` чистого процесса после импорта модуля."""
    code = textwrap.dedent(f"""
        import importlib, json, sys
        importlib.import_module({module!r})
        heavy = {HEAVY!r}
        own = ({prefix + '.agent.kernel'!r}, {prefix + '.infra'!r}, {prefix + '.domain'!r},
               {prefix + '.common.config'!r}, {prefix + '.common.settings'!r})
        print(json.dumps(sorted(m for m in sys.modules
              if m in heavy or m.split('.')[0] in heavy or any(m == o or m.startswith(o + '.') for o in own))))
    """)
    r = subprocess.run([sys.executable, "-c", code], cwd=path, capture_output=True, text=True, timeout=60,
                       env={"PYTHONPATH": str(path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, f"{module}: импорт упал\n{r.stderr[-2000:]}"
    return json.loads(r.stdout)


@pytest.mark.parametrize("path", _agent_contracts() or [None], ids=lambda p: str(p) if p else "нет-договоров")
def test_importing_an_agent_contract_pulls_in_nothing_heavy(path):
    """Бот импортирует договор агента ради типов: база, aiogram, ядро агента и
    прежние пакеты в его процесс через договор не попадают."""
    if path is None:
        pytest.skip("договоров агента ещё нет — работает самопроверка ниже")
    heavy = heavy_after_import(module_name(path), ROOT)
    assert heavy == [], f"{path.relative_to(ROOT)} при импорте тянет {heavy}"


def test_the_agent_package_itself_imports_light():
    """Пакет agent — родитель каждого договора: его `__init__` тоже ничего не тянет."""
    assert heavy_after_import("awgbot.agent", ROOT) == []


def test_the_heavy_import_check_sees_a_contract_that_drags_the_kernel(fake_tree):
    """Сторож сторожа на подставном пакете: чистый договор — пусто; договор,
    импортирующий store (а тот — ядро с sqlite3), — ловится."""
    assert heavy_after_import("awgfake.agent.devices.api", fake_tree, "awgfake") == []
    (fake_tree / "awgfake" / "agent" / "devices" / "model.py").write_text(
        "from awgfake.agent.users import store\n", encoding="utf-8")
    heavy = heavy_after_import("awgfake.agent.devices.model", fake_tree, "awgfake")
    assert "sqlite3" in heavy and "awgfake.agent.kernel.db" in heavy, heavy
    (fake_tree / "awgfake" / "agent" / "users" / "model.py").write_text(
        "from awgfake.common import settings\n", encoding="utf-8")
    assert heavy_after_import("awgfake.agent.users.model", fake_tree, "awgfake") == ["awgfake.common.settings"]
