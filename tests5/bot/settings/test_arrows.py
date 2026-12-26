"""«📊 ↑ и ↓ у трафика» в «🔧 Сервис»: по умолчанию выключено; кнопка несёт положение, которого хотят, и пишет его в
хранилище бота, а не ключом агента; раздел сразу рисуется с новым положением, следующее нажатие — тоже; положение входа
держится в памяти и на показ из хранилища не читается; кнопка без положения — устаревшая; главная вне обновления
получает признак так же, как у входа.

Цена ошибки: администратор включил разбивку, а экраны её не показывают до перезапуска бота; двойное касание «включить»
выключает обратно; кнопка прежнего выпуска молча переключает показ; каждый экран лишний раз читает хранилище; настройка
показа уходит агенту и в резервную копию; во время переезда экран раздела не влезает в высоту.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from aiogram import Bot, Dispatcher

from awgbot.agent.access.model import Who
from awgbot.agent.migration.model import MigrationState
from awgbot.bot import main as bot_main
from awgbot.bot.callbacks import SetCB
from awgbot.bot.middleware import ARROWS
from awgbot.bot.place import Place
from awgbot.bot.store import meta, open_store
from awgbot.render import toggle
from awgbot.render.settings import service as words
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import stand
from tests5.bot.test_main import TOKEN, WHO
from tests5.kit.tg import Tg

OPEN = SetCB(sec="svc")
ON, OFF = SetCB(sec="svc", act="do", key="arrows", val="on"), SetCB(sec="svc", act="do", key="arrows", val="off")


def _row(html: str) -> str:
    """Строка раздела с тумблером."""
    return next(line for line in html.splitlines() if words.ARROWS in line)


def _offers(html: str) -> str:
    """Какое положение предлагает кнопка строки."""
    got = [d for d in _card.datas(_row(html)) if d.startswith("set:svc:do:arrows:")]
    assert len(got) == 1, got
    return got[0]


async def test_it_is_off_by_default_and_the_button_offers_to_turn_it_on(sockdir):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        assert toggle.OFF in _row(h.shown) and _offers(h.shown) == ON.pack()
        assert words.ARROWS_NOTE in h.shown
        assert await h.s.db.run(meta.arrows) is False


async def test_turning_it_on_writes_the_bot_store_and_the_same_screen_already_shows_it(sockdir):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.press(ON)
        assert h.answers[-1] == (toggle.said(words.ARROWS_SAID, True), False)
        assert await h.s.db.run(meta.arrows) is True
        assert toggle.ON in _row(h.shown) and _offers(h.shown) == OFF.pack()
        assert h.settings.calls_of("set") == [], "настройка показа ушла агенту"
        await h.press(OPEN)                                 # память входа сброшена: следующее нажатие — с новым
        assert _offers(h.shown) == OFF.pack()
        await h.press(OFF)
        assert h.answers[-1] == (toggle.said(words.ARROWS_SAID, False), False)
        assert await h.s.db.run(meta.arrows) is False and _offers(h.shown) == ON.pack()


async def test_a_double_press_of_on_leaves_it_on(sockdir):
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await asyncio.gather(h.press(ON), h.press(ON))
        assert await h.s.db.run(meta.arrows) is True
        await h.press(OPEN)
        assert _offers(h.shown) == OFF.pack()


async def test_the_row_stays_while_a_move_runs(sockdir):
    async with stand(sockdir) as h:
        h.modules["migration"].reset("state").answer("state", MigrationState(stage="running"))
        await h.press(OPEN)
        assert words.MOVING in h.shown and _offers(h.shown) == ON.pack() and words.ARROWS_NOTE in h.shown


async def test_a_button_without_a_position_is_stale_and_changes_nothing(sockdir):
    async with stand(sockdir) as h:
        for val in ("", "flip"):
            await h.press(SetCB(sec="svc", act="do", key="arrows", val=val))
            assert h.answers[-1][1], "устаревшая кнопка — окном"
        assert await h.s.db.run(meta.arrows) is False and _card.bodies(h.s) == []


async def test_the_entry_holds_the_mark_in_memory_till_it_is_forgotten(sockdir):
    """Показ хранилище не читает: запись мимо раздела видна только после сброса памяти входа."""
    async with stand(sockdir) as h:
        await h.press(OPEN)
        await h.s.db.run(meta.set_arrows, True)
        await h.press(OPEN)
        assert _offers(h.shown) == ON.pack()
        h.s.gate.forget(None)
        await h.press(OPEN)
        assert _offers(h.shown) == OFF.pack()


async def test_the_main_screen_outside_an_update_gets_the_mark_of_the_entry(tmp_path):
    got: list[dict[str, Any]] = []

    class Access:
        async def whoami(self) -> Who:
            return replace(WHO, roles=["admin"])

    class Link:
        def of(self, api: Any, name: str) -> Access:
            return Access()

    async def main(bot: Any, place: Place, **data: Any) -> None:
        got.append(data)
    dp = Dispatcher()
    dp["link"] = Link()
    db = open_store(tmp_path)
    try:
        meta.set_arrows(db, True)
        await bot_main._panel(dp, db, main)(Bot(TOKEN, session=Tg()), Place(77))
        assert [d[ARROWS] for d in got] == [True]
    finally:
        db.close()
