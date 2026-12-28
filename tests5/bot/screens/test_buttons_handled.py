"""Кнопка без обработчика: данные каждой кнопки эталонов под сценарием разбирает фильтр данных кнопок одного из
маршрутов роли (кроме ответа на устаревшую кнопку), и фильтр роли этого маршрута — по цепочке маршрутизаторов —
пропускает роль чата, который кнопку видит: чат снимка — роль файла эталонов (у снимка, где шаг сменил роль чата, —
новая, `BECOMES`); чужой чат «админ» — администратор;
прочий чужой — пользователь или держатель (достаточно одного). Фильтры шага диалога считаются пройденными. Кроме
закрытого перечня `unhandled.txt` — кнопок, ведущих в ещё не написанные разделы, по группам разделов-владельцев (имя
группы — имя маршрутизатора раздела): перечень закрыт в обе стороны, и строка, чья кнопка уже обрабатывается, — тоже провал (перечень только убывает).

Цена ошибки: на экране, который показан человеку, кнопка, которая отвечает «кнопка устарела» и не делает ничего, —
в том числе кнопка, чей обработчик есть, но у другой роли (уведомление владельцу с кнопкой, которую разбирает только
маршрут администратора).
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from aiogram import F, Router

from awgbot.bot.callbacks import Menu
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers import door
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.store.msgs import HIDES
from awgbot.render import links as grammar
from awgbot.render.textfmt import rich
from tests5.bot.screens.kit import catalog, scenarios
from tests5.bot.screens.kit.presses import BUTTON, NOT_PRESSES, Chain, chains, handlers as role_handlers, taken
from tests5.bot.screens.kit.shots import PEERS
from tests5.bot.screens.kit.unhandled import listed
from tests5.bot.screens.kit.world import ADMIN as ADMIN_TG

WORD = {"admin": "server", "client": "server", "guest": "server"}
FILE_ROLES = {"admin": (ADMIN,), "client": (CLIENT,), "guest": (INVITED,)}
ADMIN_CHAT = PEERS[ADMIN_TG]                 # подпись чужого чата администратора в ленте
# снимки, после шага которых чат снимка — другой роли, чем файл эталонов: гость предъявил код профиля и стал
# пользователем — приветствие и главная под шагом уже пользователя
BECOMES = {"gst.code.upgrade": "client", "gst.code.upgrade.over": "client"}


def chat_role(name: str, to: str, sid: str = "") -> tuple[str, tuple[str, ...]]:
    """(подпись строки перечня, роли) чата, который видит кнопку: `to` — адресат вызова ленты, пусто — чат снимка
    `sid`."""
    if to == "":
        own = BECOMES.get(sid, name)
        return own, FILE_ROLES[own]
    if to == ADMIN_CHAT:
        return "admin", (ADMIN,)
    return "client", (CLIENT, INVITED)


async def pressable(name: str, to: str, data: str, handlers: Sequence[Chain], sid: str = "") -> bool:
    return any([await taken(data, handlers, role) for role in chat_role(name, to, sid)[1]])


async def unhandled() -> set[str]:
    """«<роль чата> <префикс:действие>» кнопок эталонов под сценарием, которых не разбирает ни один маршрут роли
    чата, который их видит."""
    covered = scenarios.covered()
    out: set[str] = set()
    for name in catalog.FILES:
        handlers = role_handlers(WORD[name])
        seen: set[tuple[str, str, str]] = set()
        for sid, (_, block) in catalog.load(name).items():
            if sid not in covered:
                continue
            for to, calls in catalog.streams(block)[1].items():
                for data in (m.group(1) or m.group(2) for call in calls for line in call for m in BUTTON.finditer(line)):
                    who = chat_role(name, to, sid)[0]           # одна кнопка у разных ролей — разные проверки
                    if data in HIDES or data.startswith(NOT_PRESSES) or (who, to, data) in seen:
                        continue
                    seen.add((who, to, data))
                    if not await pressable(name, to, data, handlers, sid):
                        out.add(f"{who} {':'.join(data.split(':')[:2])}")
    return out


async def test_every_button_under_a_scenario_is_handled_but_the_listed_ones() -> None:
    groups = listed()
    lines = [line for group in groups.values() for line in group]
    assert len(lines) == len(set(lines)), "строка в двух группах"
    assert await unhandled() == set(lines)


async def test_a_door_counts_only_where_its_screen_is() -> None:
    doors = [(F.data.startswith(rich.GO),), *chains(door.make_router())]
    for to, roles in (("sub", {CLIENT}), ("rf", {CLIENT, INVITED}), ("dev-7", {ADMIN, CLIENT, INVITED}), ("cl-7", {ADMIN}),
                      (grammar.REFRESH, {ADMIN}), ("nowhere", set())):
        assert {r for r in (ADMIN, CLIENT, INVITED) if await taken(rich.GO + to, doors, r)} == roles, to


def test_the_buttons_are_found_under_the_message_and_in_its_text() -> None:
    line = f"  [⬅️ Меню | m:main] {rich.word('a', 'm:info')}{rich.button('b', 'dd:1:ask', 'danger')}<tg-button type=\"copy_text\" text=\"data=x\">c</tg-button>"
    assert [m.group(1) or m.group(2) for m in BUTTON.finditer(line)] == ["m:main", "m:info", "dd:1:ask"]


def test_the_groups_of_the_list_are_parsed_and_a_line_without_an_owner_is_refused(tmp_path) -> None:
    path = tmp_path / "x.txt"
    path.write_text("# слова\n\n== a.b — раздел\n# про строку\nadmin d:open\n\n== c — пустой\n")
    assert listed(path) == {"a.b": ["admin d:open"], "c": []}
    path.write_text("admin d:open\n== a — раздел\n")
    with pytest.raises(AssertionError, match="до первой группы"):
        listed(path)


# ── сторож по роли чата ─────────────────────────────────────────────────────

async def _noop(*_: Any) -> None:
    return None


def _section(role: str, action: str) -> Router:
    """Раздел роли: фильтр роли — на верхнем маршрутизаторе, обработчик — во вложенном (как у разделов бота)."""
    top, inner = Router(name=f"{role}.top"), Router(name=f"{role}.inner")
    top.callback_query.filter(RoleFilter(role))
    inner.callback_query.register(_noop, Menu.filter(F.action == action))
    top.include_router(inner)
    return top


async def test_a_button_of_the_snapshot_chat_counts_only_with_a_route_of_the_file_role() -> None:
    admin_only = list(chains(_section(ADMIN, "gen_link")))
    data = Menu(action="gen_link").pack()
    assert not await pressable("client", "", data, admin_only)
    assert not await pressable("guest", "", data, admin_only)
    assert await pressable("admin", "", data, admin_only)
    assert await pressable("client", "", data, list(chains(_section(CLIENT, "gen_link"))))


async def test_a_button_sent_to_the_admin_chat_counts_only_with_an_admin_route() -> None:
    data = Menu(action="unassigned").pack()
    assert await pressable("client", ADMIN_CHAT, data, list(chains(_section(ADMIN, "unassigned"))))
    for role in (CLIENT, INVITED):
        assert not await pressable("client", ADMIN_CHAT, data, list(chains(_section(role, "unassigned"))))


async def test_a_button_sent_to_another_person_counts_with_a_user_or_a_holder_route() -> None:
    data = Menu(action="devices").pack()
    for role in (CLIENT, INVITED):
        assert await pressable("admin", "пользователь", data, list(chains(_section(role, "devices"))))
    assert not await pressable("admin", "пользователь", data, list(chains(_section(ADMIN, "devices"))))
    assert chat_role("admin", "пользователь")[0] == chat_role("gateway", "tg 77")[0] == "client"
