"""Стенд раздела устройств администратора над собранной ролью сервера: типичная установка, администратор на главной,
вызовы бота к агенту — перечнем имён (`spy`), отказ агента на нужном вызове — подменой ответа до провода.

    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        seen = spy(monkeypatch)
        await twice(s, DelDeviceCB(device_id=4, stage="confirm"))
        assert seen.count("devices.remove") == 1
"""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from aiogram.filters.callback_data import CallbackData

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Seat
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.bot import agent
from awgbot.proto.errors import ApiError, RemoteError
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Stand, stand
from tests5.bot.screens.kit.world import ADMIN, World

Data = CallbackData | str


@contextlib.asynccontextmanager
async def admin_on(tmp_path: Any, monkeypatch: Any, sockdir: str,
                   world: Callable[[World], Awaitable[None]] = WP.people) -> AsyncIterator[Stand]:
    """Мир `world`, администратор открыл главную."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await world(s.world)
        await s.bot.deliver()
        await s.bot.say(ADMIN, "/start")
        await s.bot.deliver()
        yield s


def spy(monkeypatch: Any, fails: dict[str, list[ApiError]] | None = None) -> list[str]:
    """Имена вызовов бота к агенту по порядку; `fails` — отказы по имени вызова, по одному на вызов, до провода."""
    seen: list[str] = []
    real = agent._Wire.call
    left = fails if fails is not None else {}

    def call(self: Any, method: str, params: Any = None, **kw: Any) -> Any:
        seen.append(method)
        if left.get(method):
            raise RemoteError.of(left[method].pop(0), agent.VIA)       # как пришёл бы от агента по проводу
        return real(self, method, params, **kw)
    monkeypatch.setattr(agent._Wire, "call", call)
    return seen


def _packed(data: Data) -> str:
    return data if isinstance(data, str) else data.pack()


async def press(s: Stand, data: Data) -> None:
    await s.bot.press(ADMIN, _packed(data))
    await s.bot.deliver()


async def say(s: Stand, said: str) -> None:
    await s.bot.say(ADMIN, said)
    await s.bot.deliver()


async def twice(s: Stand, data: Data) -> None:
    """Два касания одной кнопки одного меню — одновременно."""
    mid = s.bot.live(ADMIN)
    await asyncio.gather(s.bot.press(ADMIN, _packed(data), mid), s.bot.press(ADMIN, _packed(data), mid))
    await s.bot.deliver()


async def twice_said(s: Stand, said: str) -> None:
    """Два одинаковых сообщения подряд — одновременно."""
    await asyncio.gather(s.bot.say(ADMIN, said), s.bot.say(ADMIN, said))
    await s.bot.deliver()


def toasts(s: Stand) -> list[str]:
    return [str(m.text or "") for name, m in s.bot.tg.calls if name == "answerCallbackQuery"]


def shown(s: Stand) -> list[str]:
    """Тексты правок и новых сообщений бота по порядку."""
    return [str(m.text) for name, m in s.bot.tg.calls if name in ("editMessageText", "sendMessage")]


def bodies(s: Stand) -> list[str]:
    """Тела показов по порядку: богатое — его HTML, прочее — текст."""
    return [m.rich_message.html if getattr(m, "rich_message", None) is not None else str(getattr(m, "text", None) or "")
            for name, m in s.bot.tg.calls if name in ("editMessageText", "sendMessage", "sendRichMessage")]


async def device(s: Stand, n: int) -> Device:
    got: Device = await s.world.wire(ADMIN, devices_api.Api, "devices", "get", n)
    return got


async def seats(s: Stand, p: int) -> Seat:
    got: Seat = await s.world.wire(ADMIN, devices_api.Api, "devices", "seats", p)
    return got


async def usage(s: Stand, n: int) -> DeviceUsage:
    got: DeviceUsage = await s.world.wire(ADMIN, traffic_api.Api, "traffic", "of_device", n)
    return got


async def dialog_of(s: Stand) -> Any:
    """Данные диалога чата администратора."""
    dp = s.bot.dp
    return await dp.fsm.get_context(bot=s.bot.bot, chat_id=ADMIN, user_id=ADMIN).get_data()


__all__ = ["ADMIN", "admin_on", "bodies", "device", "dialog_of", "press", "say", "seats", "shown", "spy", "toasts", "twice",
           "twice_said", "usage"]
