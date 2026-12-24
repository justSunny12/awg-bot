"""api.py — исполнение ботом порта интерфейса агента (`agent/channels/telegram/api.py` `Ui`).

Не договор: договор порта — у агента, здесь его исполнитель (`UiPort`). Агент зовёт его по соединению бота
(`bot.<операция>`); методы синхронные — их зовут потоки исполнителя соединения, а сеть идёт в цикле событий
процесса.

`identity` — из памяти: итог последнего разговора с Telegram о текущем токене — `getMe` на старте (`ask`, затем
`named`), дальше смены, которые видит посредник опроса (`tg/alive.py`: связь пропала, вернулась, токен не принят);
сеть в этом вызове не ходит, свежесть — до ответа опроса. `getme(token)` — `getMe` чужого токена временной сессией, не дольше `GETME_S`: ниже 5 с класса
чтения у заглушки агента, чтобы агент получил ответ бота, а не свой `timeout`. Telegram токен не принял —
`failed{why: token}`; не ответил — `None` (агент поставит токен без пробы, итог скажет бот на новом токене).
Токен не идёт ни в журнал, ни в данные отказа.

`ui_export` — часть интерфейса для копии из своей базы (`store/part.py`) дескриптором безымянного файла: без сети,
укладывается в класс чтения. `ui_import(part)` — приём части при работающем боте (восстановление копии): содержимое
читается с пределом агента, ложится только часть своего бота, повтор той же части не применяется. Номер своего
бота — из токена (`bot`, без сети), а не из `getMe`: Telegram, не ответивший на старте или пропавший позже, не делает
свою часть чужой. Токен не по форме — номера нет: обе операции отказывают `unavailable{why: unnamed}` (агент оставит
ждущую часть файлом, копия ляжет без части). Агент зовёт все четыре операции (`SERVED` — из `bot/agent.py`, где порт
регистрируется).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
from typing import Callable, Final, Mapping

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramNotFound, TelegramUnauthorizedError
from aiogram.utils.token import TokenValidationError

from awgbot.agent.channels.telegram.model import TOKEN, AdapterInfo, AdapterWhy, BotIdentity, UiLoaded
from awgbot.bot.agent import SERVED
from awgbot.bot.store import Db, part as ui_part
from awgbot.bot.tg import session as tg_session
from awgbot.proto import fdio
from awgbot.proto.errors import ApiError
from awgbot.proto.types import BotToken, Fd

log = logging.getLogger("awgbot.bot.api")

GETME_S: Final = 4.0                     # проба чужого токена: ниже 5 с класса чтения у заглушки агента
SPARE_S: Final = 0.5                     # перескок между потоком исполнителя и циклом событий
UNNAMED: Final = "unnamed"               # номера своего бота нет (токен не по форме): части не снять и не принять
# Причины отказов, которые бот поднимает сам как исполнитель порта интерфейса, — по виду отказа (слова
# соединения с агентом — `proto/errors.WIRE_WHY`, `failed{why: token}` — перечень модуля канала агента).
# Закрыт в обе стороны сторожем `tests5/arch/test_why_lists.py`.
WHY: Final[Mapping[str, frozenset[str]]] = {
    "unavailable": frozenset({"unnamed"}),
    "limit": frozenset({"size"}),
}

Sessions = Callable[[], BaseSession]

# Telegram ответил и токен не принял (отозван, неверен); прочее — Telegram не ответил: сеть, срок, ответ 5xx
_REFUSED: Final = (TelegramUnauthorizedError, TelegramNotFound)


def _cut(value: str | None, size: int) -> str:
    return (value or "")[:size]


def _unnamed(why: AdapterWhy) -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=None, username="", name="", ok=False, why=why)


async def ask(bot: Bot) -> AdapterInfo:
    """`getMe` своего токена — итог для `UiPort.named`. Токен не принят — `why=refused`, не ответил —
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


class UiPort:
    """Исполнитель порта `Ui` в процессе бота. `loop` — цикл событий процесса (в нём ходит сеть), `sessions` —
    откуда брать сессию Bot API временному боту пробы, `db` — своя база (часть интерфейса копии), `bot` — номер
    своего бота из токена (`None` — токен не по форме). До первого `named` бот «не назвал себя»: `ok` ложь,
    `why=unreachable`."""

    def __init__(self, loop: asyncio.AbstractEventLoop, *, db: Db, bot: int | None,
                 sessions: Sessions = tg_session.make, ceiling: float = GETME_S) -> None:
        self._loop: Final = loop
        self._db: Final = db
        self._bot: Final = bot
        self._sessions: Final = sessions
        self._ceiling: Final = float(ceiling)
        self._info = _unnamed("unreachable")

    def named(self, info: AdapterInfo) -> None:
        """Итог последнего разговора с Telegram о текущем токене (`ask` на старте, затем `tg/alive.py`): его отдаёт
        `identity`."""
        self._info = info

    def identity(self) -> AdapterInfo:
        return self._info

    def getme(self, token: BotToken) -> BotIdentity | None:
        future = asyncio.run_coroutine_threadsafe(self._probe(token), self._loop)
        try:
            return future.result(self._ceiling + SPARE_S)
        except concurrent.futures.TimeoutError:
            future.cancel()
            return None
        except concurrent.futures.CancelledError:                # цикл остановлен, не дождавшись ответа
            return None

    def ui_export(self) -> Fd:
        return fdio.fd_of(ui_part.export(self._db, self._own()))

    def ui_import(self, part: Fd) -> UiLoaded:
        try:
            bot = self._own()
            data = fdio.read_fd(part)
        finally:
            os.close(part)                               # дескриптор запроса передан методу: закрыть — его дело
        if data is None:
            raise ApiError("limit", {"why": "size", "max": fdio.PART_MAX})
        return ui_part.load(self._db, data, bot)

    def _own(self) -> int:
        if self._bot is None:
            raise ApiError("unavailable", {"why": UNNAMED})
        return self._bot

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


__all__ = ["GETME_S", "UiPort", "SERVED", "Sessions", "UNNAMED", "ask"]
