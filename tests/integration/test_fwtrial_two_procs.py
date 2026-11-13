"""Итог проверки входа между ботом и командой терминала: такт бота (задание
планировщика, его события доставляет интерфейс очереди) и опрос терминала (`poll`
перед новой пробой) над одной кончившейся пробой — итог доходит до чата
ровно один раз.

Цена ошибки: итог потерян — сообщение с кнопкой отката висит в чате вечно;
итог дважды — два сообщения о конце одной проверки, второе — после того, как
человек уже начал следующую.

Служба хоста — подставная на уровне порта модуля (как в test_fwtrial.py), база,
сервисы и планировщик — настоящие, Telegram — `fake_bot`.
"""
from __future__ import annotations

import types

import pytest

from awgbot.domain import fwtrial
from awgbot.runtime.scheduler import setup_scheduler
from tests import eventkit
from tests.integration import test_fwtrial as _ft
from tests.integration.test_fwtrial import _age, _msg, _start

world, svc = _ft.world, _ft.svc                           # фикстуры — общие с test_fwtrial.py
pytestmark = pytest.mark.integration


@pytest.fixture()
def chat(svc, fake_bot):
    """Такт пробы бота с доставкой его событий интерфейсом и всё, что дошло до чата: от бота
    (`bot`) и от терминала (`term`). `in_flight` — что сделать, пока сообщение бота в пути (до
    подтверждения доставки очереди)."""
    got = types.SimpleNamespace(bot=[], term=[], in_flight=None)
    job = setup_scheduler(svc, fake_bot, svc.db).get_job("fw_trial").func
    send = fake_bot.send_message

    async def send_message(chat_id, text, **kw):
        hook, got.in_flight = got.in_flight, None
        if hook is not None:
            hook()
        got.bot.append(text)
        return await send(chat_id, text, **kw)
    fake_bot.send_message = send_message

    async def tick():
        await job()
        await eventkit.deliver(svc, fake_bot)
    got.tick = tick
    return got


def _poll(world, chat) -> None:
    """Команда терминала перед новой пробой: итог прошлой — в чат."""
    ended = fwtrial.poll(world.db)
    if ended is not None:
        chat.term.append(ended[0])


async def test_the_poll_after_the_bot_has_told_the_outcome_says_nothing(chat, world):
    _start(world)
    _msg(world)
    _age(world, past=True)
    await chat.tick()
    _poll(world, chat)
    assert (len(chat.bot), chat.term) == (1, []), "итог, сообщённый ботом, терминал прислал ещё раз"


async def test_the_bot_tick_after_the_poll_has_told_the_outcome_says_nothing(chat, world):
    _start(world)
    _msg(world)
    _age(world, past=True)
    _poll(world, chat)
    await chat.tick()
    await chat.tick()
    assert (chat.bot, chat.term) == ([], [fwtrial.EXPIRED]), "итог, сообщённый терминалом, бот прислал ещё раз"


async def test_a_poll_while_the_bot_is_sending_the_outcome_does_not_send_it_again(chat, world):
    """Такт бота взял итог и шлёт его (Telegram отвечает секунды); в это время
    человек запускает в терминале новую пробу, и команда опрашивает итог прошлой.
    До чата итог должен дойти один раз."""
    _start(world)
    _msg(world)
    _age(world, past=True)
    chat.in_flight = lambda: _poll(world, chat)
    await chat.tick()
    await chat.tick()
    assert len(chat.bot) + len(chat.term) == 1, f"итог в чате дважды: от бота {len(chat.bot)}, от терминала {chat.term}"
