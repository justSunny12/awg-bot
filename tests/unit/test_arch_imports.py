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
    bot    → proto, common, render, bot
    aiogram — только в bot

В счёт идут ленивые импорты внутри функций, относительные и строковые
(`importlib.import_module("…")`, `__import__("…")`). Прежние пакеты
(domain, infra, runtime, util) сами не ограничиваются — они уходят переездом,
но новые части не вправе тянуть их. Что нарушает правила сегодня, записано в
tests/fixtures/arch_imports_legacy.txt; список только убывает.

Цена ошибки: импорт агента из core затянет в процесс root всю логику с её
зависимостями — то, ради чего root отделён, теряется молча; ленивый импорт
aiogram вне бота роняет шлюз без адаптера в момент вызова, а не на старте;
отменённая граница потом не восстанавливается без нового переезда.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT, breaks, imports, module_name

pytestmark = pytest.mark.unit

LEGACY = ROOT / "tests" / "fixtures" / "arch_imports_legacy.txt"
# новые части и файлы: для них списка наследия нет и не будет
NEW = ("awgbot.proto", "awgbot.core", "awgbot.render", "awgbot.common.log",
       "awgbot.common.timeouts", "awgbot.agent")
NEW_EXACT = ("awgbot.agent",)          # из agent новый только __init__; прочее в нём переехало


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


def _is_new(module: str) -> bool:
    for prefix in NEW:
        if prefix in NEW_EXACT:
            if module == prefix:
                return True
        elif module == prefix or module.startswith(prefix + "."):
            return True
    return False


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


def test_new_parts_never_appear_in_the_legacy_list():
    """Новые части начинаются чистыми: прятать их нарушение в список нельзя."""
    hidden = [ln for ln in _legacy_lines() if _is_new(ln.split(" -> ")[0])]
    assert not hidden, (
        "у новых частей нет наследия — нарушение исправляется в коде, "
        "а не записывается в список:\n" + "\n".join(hidden))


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
    ("awgbot.render.fmt", "awgbot.agent.devices.model", True),
    ("awgbot.proto.frame", "yaml", True),
    ("awgbot.common.settings", "ruamel.yaml", False),
    ("awgbot.common.settings", "awgbot.proto.types", True),
    ("awgbot.common.config", "requests", True),
    ("awgbot.render", "awgbot.proto.types", False),
    ("awgbot.render.fmt", "awgbot.agent", True),
    ("awgbot.core.fw", "awgbot.agent.models", True),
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
])
def test_the_rules_follow_the_table(source, target, bad):
    """Таблица правил — по шапке файла: часть, цель, сторонний пакет."""
    assert (breaks(source, target) is not None) is bad, (source, target, breaks(source, target))
