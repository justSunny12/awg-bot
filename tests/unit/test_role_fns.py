"""Функции, которые словарь роли называет строкой, и виды списков — явными импортами, без загрузки по строке.

- каждое имя «модуль:функция» из словарей ролей (главный экран, экраны ролевых разделов, свой текст
  корня настроек) бот знает, и это та самая функция, что дала бы загрузка по строке; лишних имён в
  таблице нет;
- функция берётся атрибутом своего модуля в момент вызова: подмена на модуле видна следующему вызову,
  главный экран и экраны ролевых разделов идут через неё;
- имя, которого бот не знает, — `LookupError`, а не молчание;
- импорт разделов настроек не тянет ни одного модуля, названного словарём, а главный экран основного
  бота не тянет обработчики шлюза;
- `lists._load` регистрирует виды всех четырёх модулей видов, повторный вызов ничего не меняет.

Цена ошибки: имя словаря, которого бот не знает, роняет экран роли у людей на первом нажатии; импорт
названного модуля при импорте разделов замыкает кольцо импортов обработчиков; вид списка, который не
зарегистрирован, превращает ссылку из хвоста обрезанного списка в главную без слова.
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from awgbot.bot import roles, sections
from awgbot.bot.handlers import rolefns

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
FIELDS = ("main_screen", "role_screens", "root_text")
ROLES = (roles.MAIN, roles.GATEWAY, roles.GUEST)


def _used() -> set[str]:
    return {getattr(br, f) for br in ROLES for f in FIELDS if getattr(br, f)}


def _by_string(name: str):
    mod, _, attr = name.partition(":")
    return getattr(importlib.import_module(mod), attr)


@pytest.mark.parametrize("name", sorted(_used()))
def test_a_name_from_a_role_dictionary_is_the_function_the_string_names(name):
    assert rolefns.role_fn(name) is _by_string(name)


def test_the_table_holds_exactly_the_names_the_role_dictionaries_use():
    assert set(rolefns._NAMED) == _used()


def test_a_function_replaced_on_its_module_is_seen_by_the_next_call(monkeypatch):
    from awgbot.bot.handlers import common
    sentinel = object()
    monkeypatch.setattr(common, "admin_main_parts", sentinel)
    assert rolefns.role_fn(roles.MAIN.main_screen) is sentinel


async def test_the_main_screen_and_a_role_section_go_through_the_named_function(monkeypatch):
    from awgbot.bot.handlers import gateway
    from awgbot.bot.handlers.gateway import panel
    seen = []

    async def main(services, chat_id):
        seen.append(("main", services, chat_id))
        return "main", None

    async def section(sec, services, key):
        seen.append((sec, services, key))
        return sec, None

    monkeypatch.setattr(panel, "panel_main_parts", main)
    monkeypatch.setattr(gateway, "_section", section)
    services = object()
    assert await sections.main_screen(roles.GATEWAY, services, 7) == ("main", None)
    assert await sections.screen("lan", roles.GATEWAY, services, "k") == ("lan", None)
    assert seen == [("main", services, 7), ("lan", services, "k")]


async def test_the_root_of_a_role_with_its_own_text_goes_through_the_named_function(monkeypatch):
    from awgbot.bot.handlers.settings.reserve import guest

    async def text(services):
        return f"своё:{services}"

    monkeypatch.setattr(guest, "settings_root_text", text)
    got, markup = await sections.screen("root", roles.GUEST, "s")
    assert got == "своё:s" and markup is not None


def test_an_unknown_name_is_a_lookup_error():
    with pytest.raises(LookupError):
        rolefns.role_fn("awgbot.bot.handlers.common:no_such_screen")


def _fresh(code: str) -> dict:
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=ROOT, capture_output=True, text=True,
                       timeout=60, env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_importing_the_sections_pulls_in_no_named_module_and_the_main_bot_no_gateway_screens():
    got = _fresh("""
        import json, sys
        names = ["awgbot.bot.handlers.gateway", "awgbot.bot.handlers.gateway.panel",
                 "awgbot.bot.handlers.settings.render", "awgbot.bot.handlers.settings.reserve.guest"]
        from awgbot.bot import roles, sections
        from awgbot.bot.handlers import rolefns
        at_import = [m for m in names if m in sys.modules]
        fn = rolefns.role_fn(roles.MAIN.main_screen)
        print(json.dumps({"at_import": at_import, "fn": fn.__module__ + ":" + fn.__name__,
                          "gateway": "awgbot.bot.handlers.gateway" in sys.modules}))
    """)
    assert got == {"at_import": [], "fn": "awgbot.bot.handlers.common:admin_main_parts", "gateway": False}


def test_the_list_loader_registers_every_kinds_module_once():
    got = _fresh("""
        import json, sys
        from awgbot.bot import lists
        before = sorted(m for m in sys.modules if m.startswith("awgbot.bot.lists.kinds."))
        lists._load()
        first = {name: k.build.__module__ for name, k in lists._REGISTRY.items()}
        lists._load()
        again = {name: k.build.__module__ for name, k in lists._REGISTRY.items()}
        print(json.dumps({"before": before, "modules": sorted(set(first.values())), "same": first == again}))
    """)
    kinds = [f"awgbot.bot.lists.kinds.{m}" for m in ("agent", "server", "slots", "snap")]
    assert got == {"before": [], "modules": kinds, "same": True}
