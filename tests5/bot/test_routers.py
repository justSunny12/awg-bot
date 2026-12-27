"""Маршруты роли и диспетчер (`bot/routers.py`): оба диспетчера строятся в одном процессе; листание первым,
экран «весь список» и «Скрыть» следом, устаревшая кнопка последней; маршруты — свежие объекты на каждый диспетчер; вход снаружи сообщений и нажатий;
страховка ошибок зарегистрирована; фильтр роли пропускает только свои слова; «Скрыть» и устаревшая кнопка
доходят через вход.

Цена ошибки: второй диспетчер в процессе не собирается (тесты экранов и шлюз); устаревшая кнопка перехватывает
нажатия разделов; без входа фильтры роли не видят слова роли и молчат.
"""
from __future__ import annotations

import pytest
from aiogram import Router
from aiogram.types import Message

from awgbot.bot import errors, routers
from awgbot.bot.callbacks import HideCB
from awgbot.bot.filters import RoleFilter
from awgbot.bot.middleware import Gate
from awgbot.bot.roles import MAIN
from awgbot.render import chat as words
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry, who
from tests5.bot.screens.kit.unhandled import listed

UID = 7


async def _main(bot, chat, **ctx):
    return None


def _dp(s, word: str):
    return routers.make_dispatcher(word, link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def test_two_dispatchers_build_in_one_process_with_paging_lists_and_hide_first_and_stale_last(sockdir):
    async with entry(sockdir) as s:
        first, second = _dp(s, "server"), _dp(s, "server")
        for dp in (first, second):
            names = [r.name for r in dp.sub_routers]
            assert names[:6] == ["paging", "lists", "hide", "cancel", "door", "home"] and names[-1] == "stale", names
            assert dp.errors.handlers[0].callback is errors.on_error
            assert dp["gate"] is s.gate and dp["db"] is s.db and dp["link"] is s.link and dp["port"] is s.port
            assert dp["br"] is MAIN
            assert names[6:-1] == ["admin.profiles", "admin.devices", "admin.overview", "admin.broadcast",
                                   "admin.settings", "admin.gateways", "client.subscriptions",
                                   "client.devices", "guide", "rfaccess", "lost_input"]
        ids = [id(r) for dp in (first, second) for r in dp.sub_routers]
        assert len(set(ids)) == len(ids), "маршрутизатор включён в два диспетчера"


async def test_the_entry_wraps_messages_and_presses_from_outside(sockdir):
    async with entry(sockdir) as s:
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=_main)
        gate = dp["gate"]
        assert isinstance(gate, Gate)
        assert gate in dp.message.outer_middleware and gate in dp.callback_query.outer_middleware


def test_an_unknown_role_word_is_refused():
    with pytest.raises(ValueError):
        routers.routers_for("guest", _main)


def _tree(router: Router) -> list[Router]:
    return [router, *(r for sub in router.sub_routers for r in _tree(sub))]


def test_each_router_has_named_public_handlers():
    """Узел раздела своих обработчиков не держит — только маршрутизаторы модулей; у каждого листа они есть. Пустой —
    только раздел, которого ещё нет: его кнопки ждут в `unhandled.txt`; сняты все — пустым он быть не может."""
    awaited = {name for name, lines in listed().items() if lines}
    for word in ("server",):
        for router in (r for top in routers.routers_for(word, _main) for r in _tree(top)):
            handlers = [h.callback for obs in (router.message, router.callback_query) for h in obs.handlers]
            assert router.name and (handlers or router.sub_routers or router.name in awaited), router.name
            assert not [h.__name__ for h in handlers if h.__name__.startswith("_")]


async def test_hide_and_stale_pass_through_the_entry(sockdir):
    async with entry(sockdir) as s:
        dp = _dp(s, "server")
        await dp.feed_update(s.bot, s.presses(UID, HideCB().pack(), mid=601))
        assert s.tg.names() == ["deleteMessage", "answerCallbackQuery"]
        await dp.feed_update(s.bot, s.presses(UID, "m:legacy:1", mid=602))
        assert s.tg.sent[2].text == words.STALE_MENU and len(s.main) == 1
        assert s.main[0][1]["role"] == "admin" and s.main[0][1]["db"] is s.db


async def test_the_role_filter_routes_by_the_word_of_the_entry(sockdir):
    async with entry(sockdir, who(UID, "user")) as s:
        taken: list[str] = []
        only = Router(name="only")

        @only.message(RoleFilter("admin"))
        async def admin_only(message: Message) -> None:
            taken.append("admin")

        @only.message(RoleFilter("client", "invited"))
        async def people(message: Message) -> None:
            taken.append("client")

        dp = _dp(s, "server")
        dp.include_router(only)
        await dp.feed_update(s.bot, s.says(UID, "x"))
        assert taken == ["client"]


async def test_a_list_press_of_a_kind_the_role_lacks_is_answered_silently_before_the_stale_button(sockdir):
    from awgbot.bot.callbacks import ListCB
    async with entry(sockdir) as s:
        dp = _dp(s, "server")
        await dp.feed_update(s.bot, s.presses(UID, ListCB(kind="nosuch").pack(), mid=603))
        assert s.tg.names() == ["answerCallbackQuery"] and s.main == []
