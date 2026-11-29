"""main.py — процесс бота: `python -m awgbot bot`.

Шаги старта:
1. журнал (stderr юнита, секреты токена скрыты форматтером);
2. токен — из окружения юнита (`BOT_TOKEN`, файл окружения кладёт служба хоста); нет — одна строка журнала и
   код 2, до хранилища и до aiogram: без токена боту нечего делать, а запуск ничего не должен трогать;
3. хранилище `ui.db` (`$STATE_DIRECTORY` юнита); файл чужого вида — строка журнала и код 2: бот его не трогает,
   а перезапуск этого не исправит;
4. `getMe` своего токена — до привета: на привете агент спрашивает бота, кто он, и ответ уже готов. Telegram
   токен не принял — бот не выходит: соединяется с агентом и называет этот исход (`refused`), опроса нет —
   агент сам вернёт прежний токен или поставит новый, и служба хоста перезапустит бота с ним; выход здесь
   сделал бы «не принят» неотличимым от «бот не ответил». Telegram не ответил — `unreachable`, опрос всё равно;
5. соединение с агентом и привет (агента нет — ждать с отступом); роль установки — слово привета;
6. пояс показа (`settings.zone`) — в хранилище: показ после перезапуска бота не ждёт агента; на каждом новом
   привете — снова (пока связи не было, пояс могли сменить);
7. показ профиля бота (`display.py`) — только когда Telegram назвал бота: без сети каждый запрос показа ждал
   бы своих попыток соединения, а опрос — их всех;
8. диспетчер роли и опрос. Опрос, кончившийся без остановки (сеть на старте опроса, сбой), поднимается снова с
   отступом: бот без опроса глух, а у юнита нет причины его перезапускать.
Остановка (SIGTERM, SIGINT): опрос, соединение, сессия Bot API, хранилище; код 0. Соединение больше не
восстановить (роль пропала или сменилась) — код 1, юнит соберёт бота заново.

Отказ `version` на привете — ждать, а не выходить: установщик останавливает бота и агента, пока под ними
меняется код, и запускает агента раньше бота, так что бот всегда уже на коде с диска; разные версии значат,
что агент ещё не перезапущен на новом коде, и перезапуск бота дал бы тот же код.

Исполнитель нитей цикла — не меньше `THREADS`: вызов агента ждёт ответа в нити (`bot/agent.py`), и нитей
должно хватать на всю долю бота у агента сразу, ожидание очереди событий, запись хранилища и операции порта,
которые агент зовёт у бота; стандартного исполнителя на одном ядре — пять нитей.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import signal
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Final

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.settings import api as settings_api
from awgbot.bot.agent import SELF, SHARES, Link, acting
from awgbot.bot.store import Db, Refused, meta, open_store, where
from awgbot.common import backoff, timeouts, version
from awgbot.common import log as reqlog
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.local import AGENT_SOCK

if TYPE_CHECKING:
    from aiogram import Bot, Dispatcher
    from aiogram.client.session.base import BaseSession

log = logging.getLogger("awgbot.bot")

TOKEN_ENV: Final = "BOT_TOKEN"
POLL_S: Final = 50                        # длинный опрос getUpdates: столько Telegram держит пустой ответ
AGENT_CALLS: Final = 8                    # доля класса бота у агента: столько его вызовов агент исполняет сразу
# доля агента + ожидание очереди событий + запись хранилища + операции порта, которые агент зовёт у бота
THREADS: Final = AGENT_CALLS + 1 + 1 + SHARES["agent"]

Sessions = Callable[[], "BaseSession"]
ShowMain = Callable[..., Awaitable[object]]


async def _without_main(*_: Any, **__: Any) -> None:
    """Главной роли нет: устаревшая кнопка гаснет и отвечает всплывашкой, главная не приходит."""


def _why(e: BaseException) -> str:
    return e.name if isinstance(e, RemoteError) else type(e).__name__


async def _start(link: Link) -> str:
    """Слово роли привета; роли нет — пусто (`Link.start` выходит `SystemExit(1)`: в задаче цикла он уронил бы
    весь цикл, а не только старт)."""
    try:
        return await link.start()
    except SystemExit:
        return ""


async def _zone(settings: Any, db: Db) -> bool:
    """Пояс показа от агента — в хранилище; `True` — сменился. Агент не ответил — остаётся последний известный."""
    try:
        with acting(SELF):
            got = await settings.zone()
    except Exception as e:                                       # noqa: BLE001 — показ по последнему известному
        log.warning("пояс показа не получен от агента (%s) — показ по последнему известному", _why(e))
        return False
    if await db.run(meta.zone) == got.name:
        return False
    await db.run(meta.set_zone, got.name)
    return True


async def _poll(dp: Dispatcher, bot: Bot, pause: tuple[float, float]) -> None:
    first, last = pause
    delay = first
    while True:
        try:
            await dp.start_polling(bot, polling_timeout=POLL_S, allowed_updates=dp.resolve_used_update_types(),
                                   handle_signals=False, close_bot_session=False)
            log.warning("опрос Telegram кончился без остановки — поднимаю снова")
        except Exception as e:                                   # noqa: BLE001 — бот без опроса глух
            log.warning("опрос Telegram остановился (%s) — поднимаю снова", type(e).__name__)
        await asyncio.sleep(backoff.jitter(delay))
        delay = min(last, delay * 2)


def _bot(token: str, sessions: Sessions) -> Bot | None:
    """Бот на этом токене; токен не по форме — `None`: Telegram его не примет."""
    from aiogram import Bot
    from aiogram.utils.token import TokenValidationError
    session = sessions()
    try:
        return Bot(token, session=session)
    except TokenValidationError:
        log.warning("токен бота не по форме — Telegram его не примет; опроса нет")
        return None


async def run(token: str, *, store: Path, conf: Path | None = None, sock: str = AGENT_SOCK,
              sessions: Sessions | None = None, show_main: ShowMain = _without_main,
              stop: asyncio.Event | None = None, signals: bool = False,
              pause: tuple[float, float] = (timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST),
              ride: float = timeouts.LOCAL_RIDE) -> int:
    """Процесс бота в текущем цикле событий до остановки; ответ — код выхода. `stop` — остановка извне,
    `signals` — ставить её и на SIGTERM/SIGINT."""
    from awgbot.bot import api, display, routers
    from awgbot.bot.tg import alive
    from awgbot.bot.tg import session as tg_session
    make: Sessions = sessions or tg_session.make
    loop = asyncio.get_running_loop()
    halt = stop if stop is not None else asyncio.Event()
    caught = (signal.SIGTERM, signal.SIGINT) if signals else ()
    for sig in caught:
        loop.add_signal_handler(sig, halt.set)
    try:
        db = open_store(store)
    except Refused as e:
        log.error("база бота %s чужого вида (%s) — не открываю, бот не запущен", e.path, e.found or "без отметки")
        for sig in caught:
            loop.remove_signal_handler(sig)
        return 2
    bot: Bot | None = None
    link: Link | None = None
    polling: asyncio.Task[None] | None = None
    side: set[asyncio.Task[Any]] = set()
    try:
        bot = _bot(token, make)
        info = await api.ask(bot) if bot is not None else AdapterInfo(
            provider="telegram", bot_id=None, username="", name="", ok=False, why="refused")
        port = api.Port(loop, sessions=make)
        port.named(info)
        ui: Any = port                                           # порт исполняется частью (`bot/api.py`)
        link = Link(ui, path=sock, pause=pause, ride=ride)
        starting = asyncio.ensure_future(_start(link))
        halted = asyncio.ensure_future(halt.wait())
        await asyncio.wait({starting, halted}, return_when=asyncio.FIRST_COMPLETED)
        if not starting.done():
            starting.cancel()
            await asyncio.gather(starting, return_exceptions=True)
            return 0
        halted.cancel()
        role = starting.result()
        if not role:
            return 1
        settings = link.of(settings_api.Api, "settings")
        await _zone(settings, db)
        gate: Any = None
        if bot is not None and info.why != "refused":
            if info.ok:
                await display.show(bot, db, display.read(conf or display.CONF_DIR), version.current())
            dp = routers.make_dispatcher(role, link=link, port=ui, db=db, show_main=show_main)
            gate = dp["gate"]
            bot.session.middleware(alive.Alive(link))
            polling = asyncio.ensure_future(_poll(dp, bot, pause))

        async def rezone() -> None:
            if await _zone(settings, db) and gate is not None:
                gate.forget(None)                                # пояс сменился: вход перечитает его

        def again() -> None:
            task = loop.create_task(rezone())
            side.add(task)
            task.add_done_callback(side.discard)
        link.on_connect(again)
        ended = asyncio.ensure_future(link.ended())
        halted = asyncio.ensure_future(halt.wait())
        waits: set[asyncio.Future[Any]] = {ended, halted} | ({polling} if polling is not None else set())
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        for one in (ended, halted):
            if not one.done():
                one.cancel()
        if halt.is_set():
            return 0
        return ended.result() if ended.done() and not ended.cancelled() else 1
    finally:
        if polling is not None:
            polling.cancel()
            await asyncio.gather(polling, return_exceptions=True)
        for task in list(side):
            task.cancel()
        await asyncio.gather(*side, return_exceptions=True)
        if link is not None:
            await link.close()
        if bot is not None:
            await bot.session.close()
        await asyncio.to_thread(db.close)
        for sig in caught:
            loop.remove_signal_handler(sig)
        log.info("бот остановлен")


def _journal() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(reqlog.RequestFilter())
    handler.setFormatter(reqlog.RedactingFormatter("%(levelname)s %(name)s: %(message)s%(req)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


async def _serve(token: str, store: Path) -> int:
    asyncio.get_running_loop().set_default_executor(
        concurrent.futures.ThreadPoolExecutor(max_workers=THREADS, thread_name_prefix="awg-bot"))
    return await run(token, store=store, signals=True)


def main() -> int:
    _journal()
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        log.error("нет токена бота: %s в окружении юнита пуст — бот не запущен", TOKEN_ENV)
        return 2
    return asyncio.run(_serve(token, where(os.environ)))


__all__ = ["AGENT_CALLS", "POLL_S", "THREADS", "TOKEN_ENV", "main", "run"]
