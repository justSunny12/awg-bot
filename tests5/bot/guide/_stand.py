"""Стенд раздела «❓ Как подключить» над подставным агентом: свои устройства пользователя, переданные ему или гостю,
места профиля, заведение, конфиг; главная роли — заглушкой (`conftest.py`).

    async with entry(sockdir, person()) as s:
        dp, fakes = await section(s, own=[device(1)])
        await press(s, dp, GuideCB(guide="connect", step=0))
"""
from __future__ import annotations

import dataclasses
from typing import Any, Callable, Sequence

from aiogram import Dispatcher
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Closure, DeviceClosure
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import Config
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device, Held, Seat
from awgbot.agent.traffic import api as traffic_api
from awgbot.bot import routers
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from awgbot.render import chat
from tests5.bot._agent import until
from tests5.bot.devices._gen import ADM, CONF, MID, UID, VPN, device, message, narrow
from tests5.kit.tg import ok

MAIN = "main of the role"
NEW = 9                                              # номер заведённого устройства
FREE = Seat(profile=ADM, used=1, limit=3, free=True)
FULL = Seat(profile=ADM, used=3, limit=3, free=False)


@dataclasses.dataclass
class Section:
    devices: Any
    configs: Any
    blocks: Any


async def section(s: Any, *, own: Sequence[Device] = (), held: Sequence[Held] = (),
                  seats: Callable[[], Seat] = lambda: FREE, closures: Sequence[DeviceClosure] = ()
                  ) -> tuple[Dispatcher, Section]:
    by_id = {int(d.id): d for d in own} | {int(h.device.id): h.device for h in held}

    def get(device: int) -> Device:
        if device not in by_id:
            raise ApiError("failed", {"why": NO_DEVICE})
        return by_id[device]
    devices = s.agent.module("devices", narrow(devices_api.Api, "get", "list", "lent", "held", "seats", "add")) \
        .answer_with("get", get) \
        .answer_with("list", lambda profile, after, limit: Page(items=tuple(own), next=None)) \
        .answer("lent", []).answer("held", list(held)).answer_with("seats", lambda profile: seats()) \
        .answer("add", dataclasses.replace(device(NEW, "Pad")))
    configs = s.agent.module("configs", narrow(configs_api.Api, "of_device")) \
        .answer_with("of_device", lambda device: Config(device=device, conf=CONF, vpn=VPN))  # type: ignore[arg-type]
    s.agent.module("traffic", narrow(traffic_api.Api, "of_devices", "of_held")) \
        .answer("of_devices", []).answer("of_held", [])
    blocks = s.agent.module("blocks", narrow(blocks_api.Api, "devices", "device")) \
        .answer("devices", list(closures)).answer_with("device", lambda device: Closure(reasons=[], shown=[]))
    s.tg.on("editMessageText", ok(True)).on("sendDocument", ok(message(901))).on("sendAnimation", ok(message(902))) \
        .on("deleteMessage", ok(True))
    nav.set_live(s.db, Place(UID), MID)              # нажимают живое меню
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
    return dp, Section(devices, configs, blocks)


async def press(s: Any, dp: Dispatcher, data: CallbackData | str, mid: int = MID) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data if isinstance(data, str) else data.pack(), mid=mid))


async def say(s: Any, dp: Dispatcher, text: str) -> None:
    await dp.feed_update(s.bot, s.says(UID, text))


def fsm(s: Any, dp: Dispatcher) -> FSMContext:
    return dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)


def calls(s: Any, method: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == method]


def screen(s: Any) -> str:
    """Что стоит в меню сейчас: последняя правка или меню новым сообщением."""
    last = [m for m in s.tg.sent if m.__api_method__ in ("editMessageText", "sendMessage", "sendRichMessage")][-1]
    rich = getattr(last, "rich_message", None)
    return last.text if rich is None else rich.html


def answers(s: Any) -> list[tuple[str | None, bool | None]]:
    return [(m.text, m.show_alert) for m in calls(s, "answerCallbackQuery")]


def buttons(markup: Any) -> list[str]:
    return [b.callback_data for row in (markup.inline_keyboard if markup else []) for b in row]


def stale_said(s: Any) -> bool:
    return chat.STALE_MENU in [t for t, _ in answers(s)]


__all__ = ["FREE", "FULL", "MAIN", "NEW", "Section", "answers", "buttons", "calls", "fsm", "press", "say", "screen", "section",
           "stale_said"]
