"""Кнопка без обработчика: данные каждой кнопки эталонов под сценарием разбирает фильтр данных кнопок одного из
маршрутов роли (кроме ответа на устаревшую кнопку), и фильтр роли этого маршрута — по цепочке маршрутизаторов —
пропускает роль чата, который кнопку видит: чат снимка — роль файла эталонов; чужой чат «админ» — администратор;
прочий чужой — пользователь или держатель (достаточно одного). Фильтры шага диалога считаются пройденными. Кроме
закрытого перечня `unhandled.txt` — кнопок, ведущих в ещё не написанные разделы, по группам разделов-владельцев (имя
группы — имя маршрутизатора раздела): перечень закрыт в обе стороны, и строка, чья кнопка уже обрабатывается, — тоже провал (перечень только убывает).

Цена ошибки: на экране, который показан человеку, кнопка, которая отвечает «кнопка устарела» и не делает ничего, —
в том числе кнопка, чей обработчик есть, но у другой роли (уведомление владельцу с кнопкой, которую разбирает только
маршрут администратора).
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from aiogram import F, Router
from aiogram.filters.callback_data import CallbackQueryFilter
from aiogram.types import CallbackQuery, User

from awgbot.bot import links, routers
from awgbot.bot.callbacks import Menu
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers import door
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.store.msgs import HIDES
from awgbot.render import links as grammar
from awgbot.render.textfmt import rich
from tests5.bot.screens.kit import catalog, scenarios
from tests5.bot.screens.kit.shots import PEERS
from tests5.bot.screens.kit.unhandled import listed
from tests5.bot.screens.kit.world import ADMIN as ADMIN_TG

WORD = {"admin": "server", "client": "server", "guest": "server"}
FILE_ROLES = {"admin": (ADMIN,), "client": (CLIENT,), "guest": (INVITED,)}
ADMIN_CHAT = PEERS[ADMIN_TG]                 # подпись чужого чата администратора в ленте
_BUTTON = re.compile(r"\[[^\[\]|]* \| ([^\]\s]+)\]|<tg-button [^<>]*\bdata=\"([^\"]+)\"")    # под сообщением и в тексте
_DOORS = {ADMIN: links.parse_admin, CLIENT: links.parse_client, INVITED: links.parse_guest}
_NOT_PRESSES = ("http", "tg:", "copy")

Chain = tuple[Any, ...]                      # фильтры маршрутизаторов сверху вниз и фильтры обработчика


def chains(r: Router, above: Chain = ()) -> Iterator[Chain]:
    """Цепочки фильтров нажатий: фильтр роли может стоять на любом маршрутизаторе выше обработчика."""
    own = above + tuple(f.callback for f in (r.callback_query._handler.filters or []))
    for h in r.callback_query.handlers:
        yield own + tuple(f.callback for f in (h.filters or []))
    for sub in r.sub_routers:
        yield from chains(sub, own)


def leads(data: str, role: str) -> bool:
    """Дверь `go:<параметр>` ведёт у роли на экран: маршрут у дверей один на всех, и сам по себе он не говорит ничего."""
    to = data.removeprefix(rich.GO)
    return grammar.is_list(to) or to == grammar.REFRESH and role == ADMIN or _DOORS[role](to) is not None


async def taken(data: str, handlers: Sequence[Chain], role: str) -> bool:
    """Нажатие с данными `data` в чате роли `role` разбирает хоть одна цепочка, а дверь ещё и ведёт на экран."""
    if data.startswith(rich.GO) and not leads(data, role):
        return False
    cb = CallbackQuery(id="1", from_user=User(id=1, is_bot=False, first_name="a"), chat_instance="x", data=data)
    for chain in handlers:
        datas = [f for f in chain if isinstance(f, CallbackQueryFilter)]
        if not datas:
            continue
        if any(isinstance(f, RoleFilter) and role not in f.roles for f in chain):
            continue
        if all([await f(cb) for f in datas]):
            return True
    return False


def chat_role(name: str, to: str) -> tuple[str, tuple[str, ...]]:
    """(подпись строки перечня, роли) чата, который видит кнопку: `to` — адресат вызова ленты, пусто — чат снимка."""
    if to == "":
        return name, FILE_ROLES[name]
    if to == ADMIN_CHAT:
        return "admin", (ADMIN,)
    return "client", (CLIENT, INVITED)


async def pressable(name: str, to: str, data: str, handlers: Sequence[Chain]) -> bool:
    return any([await taken(data, handlers, role) for role in chat_role(name, to)[1]])


async def unhandled() -> set[str]:
    """«<роль чата> <префикс:действие>» кнопок эталонов под сценарием, которых не разбирает ни один маршрут роли
    чата, который их видит."""
    covered = scenarios.covered()
    out: set[str] = set()
    for name in catalog.FILES:
        handlers = [c for top in routers.routers_for(WORD[name]) if top.name != "stale" for c in chains(top)]
        seen: set[tuple[str, str]] = set()
        for sid, (_, block) in catalog.load(name).items():
            if sid not in covered:
                continue
            for to, calls in catalog.streams(block)[1].items():
                for data in (m.group(1) or m.group(2) for call in calls for line in call for m in _BUTTON.finditer(line)):
                    if data in HIDES or data.startswith(_NOT_PRESSES) or (to, data) in seen:
                        continue
                    seen.add((to, data))
                    if not await pressable(name, to, data, handlers):
                        out.add(f"{chat_role(name, to)[0]} {':'.join(data.split(':')[:2])}")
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
    line = f"  [⬅️ Меню | m:main] {rich.word('a', 'm:info')}{rich.button('b', 'dd:1:ask', 'danger')}{rich.copy('c', 'data=x')}"
    assert [m.group(1) or m.group(2) for m in _BUTTON.finditer(line)] == ["m:main", "m:info", "dd:1:ask"]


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
