"""Гость сообщает админу, что основа снова в строю (Т-РУ6,
runtime/main/guest.py: _primary_back_notice) — один раз на вид сообщения.

Цена ошибки: сообщение «сервер в строю» на каждом такте (раз в несколько
секунд) — чат админа забит; «возвращаю пользователей», когда возврат не
начнётся (рычаг «по кнопке», рычаг «сразу» под интервалом между переключениями), —
админ ждёт возврата, которого не будет; «верни кнопкой» без кнопки — админ
ищет то, чего нет; «снова в строю» о сервере, который из строя не выходил
(пользователей перевели кнопкой), — неправда на первом же такте гостя.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.proto import events as ev
from awgbot.runtime.main import guest as guest_main
from tests import eventkit
from tests.conftest import FakeBot

pytestmark = pytest.mark.e2e


@pytest.fixture()
def said():
    """(аккаунт, текст) сообщений в чате: событие гостя доходит туда интерфейсом очереди."""
    return []


async def _tick(services, said_list, told, **state):
    services.guest_state_in(state)
    await guest_main._primary_back_notice(object(), services, told)
    for e in eventkit.queued(services):
        assert (e.kind, e.variant, e.role) == (ev.evt_reserveSwitch_primary_back, "manual", "admin"), e
    bot = FakeBot()
    await eventkit.deliver(services, bot)
    said_list += [(r[1], r[2]) for r in bot.records if r[0] == "send_message"]


async def test_the_immediate_lever_without_the_button_says_nothing(services, said):
    """По `st` видно только «здорова сейчас»: начнётся ли возврат на этом такте основы (здорова
    положенный срок, интервал между переключениями вышел), гостю не узнать — «возвращаю» было
    бы обещанием; о начале скажет сам возврат."""
    told: dict = {}
    for _ in range(3):
        await _tick(services, said, told, primary={"status": "alive", "healthy": True}, **{"return": "immediate"})
    assert said == []


async def test_the_immediate_lever_held_by_the_interval_says_to_press_the_button_once(services, said):
    """Рычаг «сразу», а возврат держит интервал: основа ставит `can_return` — «верни кнопкой»."""
    told: dict = {}
    for _ in range(3):
        await _tick(services, said, told, primary={"status": "alive", "healthy": True, "can_return": True},
                    **{"return": "immediate"})
    assert said == [(config.ADMIN_ID, "🟢 Сервер AWG снова в строю — верни пользователей кнопкой")]


async def test_the_button_lever_says_to_press_the_button_once(services, said):
    told: dict = {}
    for _ in range(3):
        await _tick(services, said, told, primary={"status": "alive", "healthy": True, "can_return": True},
                    **{"return": "button"})
    assert said == [(config.ADMIN_ID, "🟢 Сервер AWG снова в строю — верни пользователей кнопкой")]


@pytest.mark.parametrize("state", [
    {"primary": {"status": "dead"}, "return": "immediate"},
    {"primary": {"status": "alive", "healthy": False}, "return": "immediate"},
    {"primary": {"status": "alive", "healthy": True, "can_return": False}, "return": "button"},
    {"primary": {"status": "alive", "healthy": True}, "return": "button"},
    {},
])
async def test_nothing_is_said_while_the_primary_is_not_ready_for_the_return(services, said, state):
    await _tick(services, said, {}, **state)
    assert said == [], "сообщение о возврате, пока возвращать рано или кнопки нет"


@pytest.mark.parametrize("state", [
    {"primary": {"status": "alive", "healthy": True}, "return": "immediate"},
    {"primary": {"status": "alive", "healthy": True, "can_return": True}, "return": "button"},
])
async def test_a_move_by_the_button_is_not_a_server_back_in_service(services, said, state):
    """Пользователей перевели кнопкой — основа жива всё время: «снова в строю» не о ней."""
    told: dict = {}
    for _ in range(3):
        await _tick(services, said, told, reason="button", **state)
    assert said == []


async def test_a_primary_that_went_down_after_a_button_move_is_announced_when_it_is_back(services, said):
    told: dict = {}
    await _tick(services, said, told, reason="button", primary={"status": "alive", "healthy": True}, **{"return": "immediate"})
    await _tick(services, said, told, reason="button", primary={"status": "dead"}, **{"return": "immediate"})
    assert said == []
    for _ in range(2):
        await _tick(services, said, told, reason="button", primary={"status": "alive", "healthy": True, "can_return": True},
                    **{"return": "immediate"})
    assert said == [(config.ADMIN_ID, "🟢 Сервер AWG снова в строю — верни пользователей кнопкой")]


async def test_an_emergency_move_announces_the_primary_even_if_it_was_back_before_the_guest_looked(services, said):
    """Причина переезда — не кнопка: сервер из строя выходил, хотя гость мёртвым его уже не застал."""
    await _tick(services, said, {}, reason="dead", primary={"status": "alive", "healthy": True, "can_return": True},
                **{"return": "immediate"})
    assert len(said) == 1
