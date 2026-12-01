"""api.py — исполнение ботом порта интерфейса агента (`agent/channels/telegram/api.py` `Ui`).

Не договор: договор порта — у агента, здесь его исполнитель (`Port`). Агент зовёт его по соединению бота
(`bot.<операция>`); методы синхронные — их зовут потоки исполнителя соединения, а сеть идёт в цикле событий
процесса.

`identity` — из памяти: итог последнего разговора с Telegram о текущем токене — `getMe` на старте (`ask`, затем
`named`), дальше смены, которые видит посредник опроса (`tg/alive.py`: связь пропала, вернулась, токен не принят);
сеть в этом вызове не ходит, свежесть — до ответа опроса. `getme(token)` — `getMe` чужого токена временной сессией, не дольше `GETME_S`: ниже 5 с класса
чтения у заглушки агента, чтобы агент получил ответ бота, а не свой `timeout`. Telegram токен не принял —
`failed{why: token}`; не ответил — `None` (агент поставит токен без пробы, итог скажет бот на новом токене).
Токен не идёт ни в журнал, ни в данные отказа.

`ui_export`/`ui_import` здесь не исполняются: порт регистрируется частью (`SERVED` — из `bot/agent.py`, где он
регистрируется), агент на них получает `unknown_op` — копия снимается без части интерфейса, ждущая часть остаётся у агента файлом.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
from typing import Callable, Final

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramNotFound, TelegramUnauthorizedError
from aiogram.utils.token import TokenValidationError

from awgbot.agent.channels.telegram.model import TOKEN, AdapterInfo, AdapterWhy, BotIdentity, Token
from awgbot.bot.agent import SERVED
from awgbot.bot.tg import session as tg_session
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.bot.api")

GETME_S: Final = 4.0                     # проба чужого токена: ниже 5 с класса чтения у заглушки агента
SPARE_S: Final = 0.5                     # перескок между потоком исполнителя и циклом событий

Sessions = Callable[[], BaseSession]

# Telegram ответил и токен не принял (отозван, неверен); прочее — Telegram не ответил: сеть, срок, ответ 5xx
_REFUSED: Final = (TelegramUnauthorizedError, TelegramNotFound)


def _cut(value: str | None, size: int) -> str:
    return (value or "")[:size]


def _unnamed(why: AdapterWhy) -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=None, username="", name="", ok=False, why=why)


async def ask(bot: Bot) -> AdapterInfo:
    """`getMe` своего токена — итог для `Port.named`. Токен не принят — `why=refused`, не ответил —
    `why=unreachable`; одна строка журнала без текста ответа. Ответ aiogram запоминает в боте (`me()`): опрос
    на старте берёт его оттуда, а не вторым `getMe`."""
    try:
        me = await bot.me()
    except _REFUSED as e:
        log.warning("getMe: Telegram не принял токен бота (%s)", type(e).__name__)
        return _unnamed("refused")
    except Exception as e:                                       # noqa: BLE001 — любая иная неудача — «не ответил»
        log.warning("getMe: Telegram не ответил (%s)", type(e).__name__)
        return _unnamed("unreachable")
    return AdapterInfo(provider="telegram", bot_id=me.id, username=_cut(me.username, 64),
                       name=_cut(me.first_name, 128), ok=True)


class Port:
    """Исполнитель порта `Ui` в процессе бота. `loop` — цикл событий процесса (в нём ходит сеть), `sessions` —
    откуда брать сессию Bot API временному боту пробы. До первого `named` бот «не назвал себя»: `ok` ложь,
    `why=unreachable`."""

    def __init__(self, loop: asyncio.AbstractEventLoop, *, sessions: Sessions = tg_session.make,
                 ceiling: float = GETME_S) -> None:
        self._loop: Final = loop
        self._sessions: Final = sessions
        self._ceiling: Final = float(ceiling)
        self._info = _unnamed("unreachable")

    def named(self, info: AdapterInfo) -> None:
        """Итог последнего разговора с Telegram о текущем токене (`ask` на старте, затем `tg/alive.py`): его отдаёт
        `identity`."""
        self._info = info

    def identity(self) -> AdapterInfo:
        return self._info

    def getme(self, token: Token) -> BotIdentity | None:
        future = asyncio.run_coroutine_threadsafe(self._probe(token), self._loop)
        try:
            return future.result(self._ceiling + SPARE_S)
        except concurrent.futures.TimeoutError:
            future.cancel()
            return None
        except concurrent.futures.CancelledError:                # цикл остановлен, не дождавшись ответа
            return None

    async def _probe(self, token: str) -> BotIdentity | None:
        session = self._sessions()
        try:
            try:
                bot = Bot(token, session=session)
            except TokenValidationError:
                raise ApiError("failed", {"why": TOKEN, "check": "shape"}) from None
            try:
                me = await asyncio.wait_for(bot.get_me(), self._ceiling)
            except _REFUSED:
                raise ApiError("failed", {"why": TOKEN}) from None
            except Exception as e:                               # noqa: BLE001 — сеть, срок, ответ 5xx: «не ответил»
                log.info("проба токена: Telegram не ответил (%s)", type(e).__name__)
                return None
        finally:
            await session.close()
        return BotIdentity(id=me.id, username=_cut(me.username, 64), name=_cut(me.first_name, 128))


__all__ = ["GETME_S", "Port", "SERVED", "Sessions", "ask"]
