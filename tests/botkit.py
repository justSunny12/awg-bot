"""Бот над подставным агентом: диспетчер aiogram, макет Bot API, события чата — без базы и службы хоста.

`dispatcher(agent, *routers)` — диспетчер, как его собирает `awgbot.bot.routers.make_dispatcher`, в
части, которая от прежнего слоя не зависит: клиент агента в данных обработчика (`agent`), область
актора и ключа события — первым промежуточным слоем сообщений и нажатий, затем роутеры. Охраны
входа здесь нет (ей пока нужен профиль прежнего вида); роутерам роли, переведённым на агента,
`role=` даёт её часть, которая от прежнего слоя не зависит: роль в данных и ответ агента «кто я»
(`who`), затем мост реестра экранов (bot/screens/bridge). `store=` — хранилище бота в данных
(`store`): переведённые обработчики ведут им живое меню и служебные сообщения.

`Chat(uid)` — чат одного человека на макете сессии Bot API из tests/screens/harness.py: `press`
(нажатие кнопки живого меню), `say` (сообщение); всё, что бот сказал Telegram, — `chat.calls`.
"""
from __future__ import annotations

import datetime as _dt
import itertools
from typing import Any

from aiogram import Dispatcher, Router
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.bot.agent import AgentClient, Scope
from awgbot.bot.screens.bridge import Bridge
from tests.screens import harness


class _Role:
    """Роль человека в чате (`role`) и ответ агента «кто я» (`who`) — в данные обработчика."""

    def __init__(self, agent: AgentClient, role: str) -> None:
        self.agent, self.role = agent, role

    async def __call__(self, handler: Any, event: Any, data: dict[str, Any]) -> Any:
        data["role"] = self.role
        data["who"] = await self.agent.access.whoami()
        data["profile"] = None
        return await handler(event, data)


def dispatcher(agent: AgentClient, *routers: Router, role: str = "", store: Any = None) -> Dispatcher:
    """Диспетчер с клиентом агента `agent` и роутерами `routers` (см. шапку)."""
    dp = Dispatcher(storage=MemoryStorage())
    dp["agent"] = agent
    if store is not None:
        dp["store"] = store
    dp.message.outer_middleware(Scope())
    dp.callback_query.outer_middleware(Scope())
    if role:
        for observer in (dp.message, dp.callback_query):
            observer.outer_middleware(Bridge())
            observer.outer_middleware(_Role(agent, role))
    for router in routers:
        dp.include_router(router)
    return dp


class Chat:
    """Чат человека `uid` с ботом диспетчера `dp`: события идут через `feed_update`, как в бою."""

    def __init__(self, dp: Dispatcher, uid: int, *, name: str = "U",
                 now: _dt.datetime = _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc)) -> None:
        self.dp, self.uid, self.name = dp, uid, name
        self.session = harness.StubSession(uid, now)
        self.bot = harness.make_bot(self.session)
        self._updates = itertools.count(1)

    @property
    def calls(self) -> list[harness.Call]:
        return self.session.calls

    async def press(self, data: str) -> int:
        """Нажатие кнопки на живом меню чата; ответ — номер обновления."""
        number = next(self._updates)
        await self.dp.feed_update(self.bot, harness.callback_update(number, self.session, self.uid, self.name, data))
        return number

    async def say(self, text: str) -> int:
        """Сообщение человека; ответ — номер обновления."""
        number = next(self._updates)
        update = harness.message_update(number, self.session, self.uid, self.name, text, self.session.next_id())
        await self.dp.feed_update(self.bot, update)
        return number
