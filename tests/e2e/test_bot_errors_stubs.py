"""E2E: агент не ответил — заглушка через настоящий диспетчер роли (bot/errors.Stubs, on_error,
bot/screens/retry.py); отказ агента без перехвата — словами реестра.

Стережём:
- обработчик, у которого агент замолчал, оставляет заглушку новым сообщением, а живое меню не
  трогает; нажатие отвечено без всплывашки (значок ожидания не крутится);
- роль решает вид: администратору — подсказка и «🔄 Повторить», пользователю — одна строка без кнопок;
- агент замолчал раньше, чем решена роль, — заглушка без подсказки и администратору;
- «🔄 Повторить» собирает тот экран реестра, что несёт кнопка, на месте заглушки;
- отказ агента через клиента, который обработчик не перехватил: кнопке — всплывашка словами реестра,
  сообщению — строка без второго значка.

Цена ошибки: агент не ответил — человек без ответа, админ без подсказки, куда смотреть; заглушка
поверх живого меню — меню потеряно; подсказка с командой хоста пользователю — лишнее чужому глазу.
"""
from __future__ import annotations

import pytest
from aiogram import F
from aiogram.filters import Command

from awgbot.agent import access_cache
from awgbot.bot.agent import AgentDown
from awgbot.bot.agent.refusal import tag
from awgbot.bot.callbacks import RetryCB
from awgbot.bot.keyboards.common import BTN_RETRY
from awgbot.bot.texts.refusals import common
from awgbot.common import config
from awgbot.proto.errors import RemoteError
from tests.botagent import dispatcher_of
from tests.screens import base, harness

pytestmark = pytest.mark.e2e

ADMIN = config.ADMIN_ID


def _silent() -> AgentDown:
    return AgentDown(RemoteError("unavailable", {"why": "connect"}, via="agent"))


@pytest.fixture()
def dp(services):
    access_cache.invalidate_all()
    d = dispatcher_of("client", services)

    async def down_cb(cb):
        raise _silent()

    async def down_msg(message):
        raise _silent()

    async def core_cb(cb):
        raise tag(RemoteError("unavailable", {"via": "core"}, via="agent"), "blocks.device_block")

    async def core_msg(message):
        raise tag(RemoteError("unavailable", {"via": "core"}, via="agent"), "blocks.device_block")

    async def early(handler, event, data):
        # агент замолчал до решения роли (раньше слоя доступа)
        msg = getattr(event, "message", None)
        if msg is not None and msg.text == "/early":
            raise _silent()
        return await handler(event, data)

    d.update.outer_middleware(early)
    d.callback_query.register(down_cb, F.data == "down")
    d.callback_query.register(core_cb, F.data == "core")
    d.message.register(down_msg, Command("down"))
    d.message.register(core_msg, Command("core"))
    yield d
    access_cache.invalidate_all()


async def _run(dp, services, steps, uid=ADMIN):
    session = harness.StubSession(uid, base.NOW, base.PEERS)
    return await harness.run(dp, session, uid=uid, name="A", steps=steps, services=services)


def _sends(calls):
    return [c for c in calls if c.head.startswith("+ send")]


async def test_the_administrator_gets_a_stub_with_retry_and_the_live_menu_stays(dp, services):
    rec = await _run(dp, services, [("press", "down")])
    heads = [c.head for c in rec.calls]
    assert "~ (пустой ответ)" in heads, heads
    assert not any(h.startswith("= edit") or h.startswith("- markup") for h in heads), heads
    [sent] = _sends(rec.calls)
    assert sent.body == common.AGENT_DOWN_ADMIN
    [[button]] = sent.markup.inline_keyboard
    assert button.text == BTN_RETRY and button.callback_data == RetryCB(kind="main").pack()


async def test_a_user_gets_one_line_without_buttons(dp, services):
    from tests.screens.base import owner
    uid, _name = owner(services)
    access_cache.invalidate_all()
    rec = await _run(dp, services, [("text", "/down")], uid=uid)
    [sent] = _sends(rec.calls)
    assert sent.body == common.AGENT_DOWN_USER and sent.markup is None


async def test_silence_before_the_role_is_known_gives_the_stub_without_the_hint(dp, services):
    rec = await _run(dp, services, [("text", "/early")])
    [sent] = _sends(rec.calls)
    assert sent.body == common.AGENT_DOWN_USER and sent.markup is None


async def test_retry_draws_the_screen_the_button_carries_in_place_of_the_stub(dp, services, monkeypatch):
    from awgbot.bot.handlers.admin import panel
    services.ensure_admin_client()                   # администратор, которого знает агент: экран читает он
    asked = []
    real = panel.online_screen

    async def online(svc, chat_id):
        asked.append(chat_id)
        return await real(svc, chat_id)
    monkeypatch.setattr(panel, "online_screen", online)
    rec = await _run(dp, services, [("press", "down"), ("press", RetryCB(kind="online"))])
    assert asked == [ADMIN]
    heads = [c.head for c in rec.calls]
    assert "= edit #2" in heads, heads                  # заглушка — #2: на её месте экран
    assert not _sends(rec.calls)


async def test_an_uncaught_agent_refusal_speaks_registry_words(dp, services):
    rec = await _run(dp, services, [("press", "core")])
    assert [c.head for c in rec.calls if c.head.startswith("~")] == [f"~! {common.CORE_DOWN}"]
    rec = await _run(dp, services, [("text", "/core")])
    assert [c.body for c in _sends(rec.calls)] == [common.CORE_DOWN]
