"""Загородка бота, когда ограждение не прочитано, и слова отказа ограждения от агента.

Загородка лишённого кворума (bot/handlers/fenced.py) — удобство: правило исполняет агент.
Поэтому «не узнал» её не открывает:
- агент отказал чтению ограждения — кнопка вне раздела «🛟 Резерв» дальше не идёт, человек
  слышит слова этого отказа общим путём бота, а не слова загородки;
- агент не ответил вовсе — заглушка администратора с повтором, как у любого экрана;
- кнопка раздела «🛟 Резерв» ограждение не спрашивает и проходит при молчащем агенте;
- сборка без модуля пары — загородки нет;
- файл вне ввода — так же, как кнопка.

Отказ агента `denied{fenced}` на любом действии бот говорит словами загородки — общим
правилом реестра отказов, без перечня операций.

Цена ошибки: сбой чтения открывает загородку — кнопка идёт к обработчику прежнего слоя и
действует на хосте сервера без кворума; отказ ограждения без слов — администратор видит
«внутренняя ошибка» вместо причины.
"""
from __future__ import annotations

import pytest
from aiogram import Router
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access.model import FENCED
from awgbot.bot import errors
from awgbot.bot.agent import AgentClient, ApiError
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import Menu, RsvCB
from awgbot.bot.handlers import fenced
from awgbot.bot.screens import retry
from awgbot.bot.texts import refusals
from awgbot.bot.texts.reserve import quorum as qt
from awgbot.proto.ops import kind_of, ops_of
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import ADMIN_TG
from tests.screens import harness

pytestmark = pytest.mark.e2e

OUTSIDE = Menu(action="online").pack()
INSIDE = RsvCB(action="emerg").pack()


class Stage:
    """Диспетчер с загородкой и роутером за ней: что до него дошло — в `reached`."""

    def __init__(self, fake: FakeAgent, act: bool = False) -> None:
        self.fake = fake
        self.reached: list[str] = []
        behind = Router(name="behind")

        @behind.callback_query()
        async def pressed(cb: CallbackQuery, agent, **_):
            self.reached.append(cb.data or "")
            if act:
                await agent.devices.rename(1, "x")           # произвольное действие — без своего разбора отказов
            await cb.answer()

        @behind.message()
        async def said(message: Message, **_):
            self.reached.append("message")

        fenced.router._parent_router = None                  # роутер модульный: отцепить от диспетчера соседнего теста
        dp = dispatcher(AgentClient.connect(fake), fenced.router, behind)

        async def admin(handler, event, data):
            data["role"] = "admin"
            return await handler(event, data)
        dp.message.outer_middleware(admin)
        dp.callback_query.outer_middleware(admin)
        retry.attach(dp)                                     # заглушки и обработчик ошибок — как в сборке роли
        dp.errors.register(errors.on_error)
        self.chat = Chat(dp, ADMIN_TG)

    def toasts(self) -> list[str]:
        return [c.toast for c in self.chat.calls if c.toast]

    def sends(self) -> list[str]:
        return [c.body or "" for c in self.chat.calls if c.head.startswith("+ send")]

    async def file(self) -> None:
        s = self.chat.session
        doc = {"file_id": "DUMMYFILE", "file_unique_id": "DUMMYFILE", "file_name": "backup.tar", "file_size": 5}
        s.files["DUMMYFILE"] = b"DUMMY"
        await self.chat.dp.feed_update(self.chat.bot, harness.message_update(90, s, ADMIN_TG, "U", None, s.next_id(),
                                                                             document=doc))


# ── чтение ограждения не удалось ────────────────────────────────────────────

@pytest.mark.parametrize("name, data", [("unavailable", {"via": "core"}), ("internal", {}), ("busy", {"retry": True})])
async def test_a_refused_read_keeps_the_button_behind_the_fence(name, data):
    fake = FakeAgent()
    fake.refuse("reserve.fenced", name, data)
    stage = Stage(fake)
    await stage.chat.press(OUTSIDE)
    assert stage.reached == [], "сбой чтения ограждения открыл загородку"
    said = errors.error_toast(tag(ApiError(name, data), "reserve.fenced"))
    assert stage.toasts() == [said] and said != qt.ADMIN_FENCED, stage.toasts()


async def test_a_silent_agent_gives_the_admin_stub_not_the_button(tmp_path):
    fake = FakeAgent()
    stage = Stage(fake)
    fake.silence()
    await stage.chat.press(OUTSIDE)
    assert stage.reached == [], "молчащий агент открыл загородку"
    assert stage.sends() == [refusals.common.AGENT_DOWN_ADMIN] and not stage.toasts()


async def test_a_reserve_button_does_not_ask_and_passes_a_silent_agent():
    fake = FakeAgent()
    stage = Stage(fake)
    fake.silence()
    await stage.chat.press(INSIDE)
    assert stage.reached == [INSIDE] and not stage.sends()


async def test_a_build_without_the_pair_module_has_no_fence():
    fake = FakeAgent("gateway")
    stage = Stage(fake)
    await stage.chat.press(OUTSIDE)
    assert stage.reached == [OUTSIDE] and not stage.toasts()
    assert not [s for s in fake.calls if s.op.startswith("reserve.")]


async def test_fenced_and_not_fenced_answers_are_as_before():
    fake = FakeAgent()
    fake.answer("reserve.fenced", True)
    stage = Stage(fake)
    await stage.chat.press(OUTSIDE)
    assert stage.reached == [] and stage.toasts() == [qt.ADMIN_FENCED]
    fake.answer("reserve.fenced", False)
    await stage.chat.press(OUTSIDE)
    assert stage.reached == [OUTSIDE]


async def test_a_file_outside_input_does_not_pass_an_unread_fence():
    fake = FakeAgent()
    fake.refuse("reserve.fenced", "internal")
    stage = Stage(fake)
    await stage.file()
    assert stage.reached == [], "файл прошёл загородку при сбое чтения"
    assert stage.sends() == [errors.error_line(tag(ApiError("internal"), "reserve.fenced"))]


async def test_a_file_outside_input_gets_the_stub_from_a_silent_agent():
    fake = FakeAgent()
    stage = Stage(fake)
    fake.silence()
    await stage.file()
    assert stage.reached == [] and stage.sends() == [refusals.common.AGENT_DOWN_ADMIN]


async def test_a_text_message_is_not_held_by_an_unread_fence():
    """Загородка берёт из сообщений только файл вне ввода: текст идёт дальше, как шёл."""
    fake = FakeAgent()
    fake.refuse("reserve.fenced", "internal")
    stage = Stage(fake)
    await stage.chat.say("привет")
    assert stage.reached == ["message"] and not stage.sends()


# ── отказ ограждения от агента ──────────────────────────────────────────────

def _acts() -> list[str]:
    from awgbot.bot.agent.client import _GATEWAY, _SERVER
    return sorted({f"{module}.{op}" for _attr, module, api, _need, _without in _SERVER + _GATEWAY
                   for op, fn in ops_of(api, module).items() if kind_of(fn) == "act"})


def test_the_fence_refusal_has_the_fence_words_for_every_action():
    acts = _acts()
    assert len(acts) > 150
    other = {op: found for op in acts + ["no.such_op"]
             if (found := refusals.said("denied", {"why": FENCED}, op)) is None or found.text != qt.ADMIN_FENCED
             or found.markup}
    assert other == {}


def test_the_fence_words_are_for_the_denial_only():
    assert refusals.common.general("failed", {"why": FENCED}) is None
    assert refusals.common.general("denied", {"why": "fence"}) is None


async def test_an_action_refused_by_the_fence_is_said_with_the_fence_words():
    fake = FakeAgent()
    fake.refuse("devices.rename", "denied", {"why": FENCED})
    stage = Stage(fake, act=True)
    await stage.chat.press(INSIDE)
    assert stage.reached == [INSIDE] and stage.toasts() == [qt.ADMIN_FENCED]
