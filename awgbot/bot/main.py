"""main.py — процесс бота: `python -m awgbot bot`.

Шаги старта:
1. журнал (stderr юнита, секреты токена скрыты форматтером);
2. токен — из окружения юнита (`BOT_TOKEN`, файл окружения кладёт служба хоста); нет — одна строка журнала и
   код 2, до хранилища и до aiogram: без токена боту нечего делать, а запуск ничего не должен трогать (юнит
   не перезапускает на коде 2 и остаётся `failed`);
3. отпечаток поставки — кода в памяти, до остальной работы (как у агента и службы хоста);
4. хранилище `ui.db` (`$STATE_DIRECTORY` юнита) — до aiogram. Файл — база sqlite чужого вида: строка журнала
   и код 2, файл не тронут — перезапуск этого не исправит (юнит не перезапускает на коде 2 и остаётся
   `failed`, это видят проверка частей и `status`). Файл — не база sqlite: отложен в сторону, бот начинает с
   чистой базой (`bot/store/db.py`). Сбой диска или замок — код 1: перезапуск может помочь;
5. `getMe` своего токена — до привета: на привете агент спрашивает бота, кто он, и ответ уже готов. Ответ
   aiogram запоминает — опрос второй раз не спрашивает. Telegram токен не принял — бот не выходит:
   соединяется с агентом и называет этот исход (`refused`), опроса нет — агент сам вернёт прежний токен или
   поставит новый, и служба хоста перезапустит бота с ним; выход здесь сделал бы «не принят» неотличимым от
   «бот не ответил». Telegram не ответил — `unreachable`, опрос всё равно;
6. соединение с агентом и привет (агента нет — ждать с отступом); роль установки — слово привета;
7. пояс показа (`settings.zone`) и признак «шлюзы есть» (перечень слотов, `slots.list`) — в хранилище: показ
   после перезапуска бота не ждёт агента, а панель администратора не читает слоты на каждый показ; на каждом
   новом привете — снова (пока связи не было, их могли сменить); не ответил — остаётся последнее известное;
8. диспетчер роли и опрос (`tg/poll.py`), затем показ профиля бота (`display.py`) своей задачей — только когда
   Telegram назвал бота: без сети каждый запрос показа ждал бы своих попыток соединения, а опрос — их всех;
9. суточные такты бота (`ticks.py`) своими задачами при опросе: снимки и «Скрыть» после полуночи, имена аккаунтов;
10. цикл очереди событий (`events/loop.py`) своей задачей при опросе: без бота Telegram слать некуда — строки
   ждут у агента по своим срокам, срочное уходит его письмом;
11. на каждом привете агента (и после первого — явно: крюки, поставленные после старта, его не видят): номер
   сигнала цикла — заново, журнал отправленного — сверить; ждущая часть интерфейса из копии (`uipart.pull`, номер
   своего бота — из токена); обещание перезапуска (`restart.fulfil`, при опросе) — после пояса показа, главная
   по свежему: перезапускается агент, и бот узнаёт об этом возвратом соединения. Сбой фоновой задачи — строка
   журнала именем класса.
Шаги 5–7 идут наперегонки с остановкой: SIGTERM не ждёт ни Telegram, ни агента.

Остановка (SIGTERM, SIGINT) — по шагам, каждый с пределом (зависший шаг не оставляет следующие без закрытия,
а юнит — висеть до `TimeoutStopSec`): опрос, начатые обработчики обновлений, фоновые задачи (цикл очереди
событий снимается здесь; его ожидание `wait` в нити кончается закрытием соединения следующим шагом), соединение с
агентом, сессия Bot API, хранилище; код 0. Соединение больше не восстановить (роль пропала или сменилась) —
код 1, юнит соберёт бота заново.

Отказ `version` на привете — ждать, а не выходить: установщик останавливает бота и агента, пока под ними
меняется код, и запускает агента раньше бота, так что бот всегда уже на коде с диска; разные версии значат,
что агент ещё не перезапущен на новом коде, и перезапуск бота дал бы тот же код.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Awaitable, Callable, Final, TypeVar

from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.settings import api as settings_api
from awgbot.agent.slots import api as slots_api
from awgbot.bot.agent import SELF, Link, acting
from awgbot.bot.store import Db, Refused, meta, open_store, where
from awgbot.common import timeouts, version
from awgbot.common import log as reqlog
from awgbot.proto import hello
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.local import AGENT_SOCK

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.client.session.base import BaseSession

log = logging.getLogger("awgbot.bot")

SNAP_AT: Final = (0, 1)                   # такт снимков — 00:01 пояса показа
SNAP_SPREAD_S: Final = 300                # + до 5 минут
SNAP_STARTUP: Final = (30.0, 120.0)       # догон на старте: полночь могла пройти, пока бот стоял
# проход отложил правки (сеть, второй 429) — один повтор через 10–30 минут, остальное — следующим суткам
SNAP_RETRY: Final = (600.0, 1800.0)

T = TypeVar("T")

TOKEN_ENV: Final = "BOT_TOKEN"
STEP_S: Final = 5.0                       # с — на один шаг остановки
FOUND_CUT: Final = 64                     # столько знаков отметки вида или ошибки базы — в строку журнала
# Нити исполнителя цикла заняты, пока ждут: вызов агента (каждый — в нити до ответа, `bot/agent.py`; сразу
# агент исполняет не больше доли класса бота — `AGENT_CALLS`, остальные ждут у него места в той же нити),
# обращение к хранилищу (`Db.run`), ожидание соединения пачкой чтений (`Link.batch`), разрешение имени
# api.telegram.org (aiohttp — `getaddrinfo` в нити) и отпечаток поставки на каждом соединении с агентом.
# Операции порта, которые агент зовёт у бота, идут в пуле самого соединения, не здесь. Стандартного
# исполнителя на одном ядре — пять нитей.
AGENT_CALLS: Final = 8                    # доля класса бота у агента (`agent/serve.py` `SHARES["bot"]`)
THREADS: Final = AGENT_CALLS + 4

Sessions = Callable[[], "BaseSession"]
ShowMain = Callable[..., Awaitable[object]]   # главная роли; `None` — по слову маршрута (`handlers/home.py`)


class _Halted(Exception):
    """Остановка пришла раньше, чем кончился шаг старта."""


def _why(e: BaseException) -> str:
    return e.name if isinstance(e, RemoteError) else type(e).__name__


async def _or_halt(job: Awaitable[T], halt: asyncio.Event) -> T:
    """Шаг старта наперегонки с остановкой: остановка раньше — шаг снят, `_Halted`."""
    task = asyncio.ensure_future(job)
    halted = asyncio.ensure_future(halt.wait())
    try:
        await asyncio.wait({task, halted}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        halted.cancel()
    if not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise _Halted()
    return task.result()


async def _start(link: Link) -> str:
    """Слово роли привета; роли нет — пусто (`Link.start` выходит `SystemExit(1)`: в задаче цикла он уронил бы
    весь цикл, а не только старт)."""
    try:
        return await link.start()
    except SystemExit:
        return ""


async def _zone(settings: Any, db: Db, *, strict: bool = False) -> bool:
    """Пояс показа от агента — в хранилище; `True` — сменился. Агент не ответил — остаётся последний известный;
    `strict` — исключение наверх (циклу очереди: номер сигнала не поднимается, сигнал придёт снова)."""
    try:
        with acting(SELF):
            got = await settings.zone()
    except Exception as e:                                       # noqa: BLE001 — показ по последнему известному
        if strict:
            log.warning("пояс показа не получен от агента (%s) — сигнал придёт снова", _why(e))
            raise
        log.warning("пояс показа не получен от агента (%s) — показ по последнему известному", _why(e))
        return False
    if await db.run(meta.zone) == got.name:
        return False
    await db.run(meta.set_zone, got.name)
    return True


async def _gateways(slots: Any, db: Db) -> bool:
    """Признак «шлюзы есть» по перечню слотов агента — в хранилище; `True` — сменился. Агент не ответил —
    остаётся последний известный: устаревший признак панели вреда не делает."""
    try:
        with acting(SELF):
            present = len(await slots.list()) > 0
    except Exception as e:                                       # noqa: BLE001 — панель по последнему известному
        log.warning("перечень шлюзов не получен от агента (%s) — панель по последнему известному", _why(e))
        return False
    if await db.run(meta.gateways) == present:
        return False
    await db.run(meta.set_gateways, present)
    return True


def _bot(token: str, sessions: Sessions) -> Bot | None:
    """Бот на этом токене; токен не по форме — `None`: Telegram его не примет. Разметка сообщений по умолчанию —
    HTML, превью ссылок выключены для всех сообщений: список ссылок в уведомлении — не повод для карточки."""
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode
    from aiogram.utils.token import TokenValidationError
    session = sessions()
    try:
        return Bot(token, session=session,
                   default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    except TokenValidationError:
        log.warning("токен бота не по форме — Telegram его не примет; опроса нет")
        return None


async def _pull(link: Link, db: Db, own: int | None) -> None:
    """Ждущая часть интерфейса из копии; отказ базы уже в журнале — часть ждёт следующего привета."""
    from awgbot.bot import uipart
    from awgbot.bot.store import DbError
    with contextlib.suppress(DbError):
        await uipart.pull(link, db, own)


def _panel(dp: Any, db: Db, show_main: ShowMain | None) -> Any:
    """Главная роли новым сообщением в чат вне обновления — для обещания перезапуска и ночной уборки выданного: роль и данные —
    как у входа (`whoami` от имени человека чата, пояс показа из хранилища). Незнакомцу главной нет."""
    from awgbot.agent.access import api as access_api
    from awgbot.bot.handlers import home
    from awgbot.bot.lists import msgs
    from awgbot.bot.middleware import clock_for, route
    from awgbot.bot.place import Place
    main = show_main if show_main is not None else home.show_main

    async def panel(bot: Bot, place: Place, *, silent: bool = False) -> None:
        who = await dp["link"].of(access_api.Api, "access").whoami()
        role = route(who)
        if role is None:
            return
        # главная — новый вход, как `/start`: начатый до перезапуска диалог ждал бы ввода под новой главной
        await dp.fsm.get_context(bot, chat_id=place.chat, user_id=place.chat).clear()
        clock = clock_for(role, await msgs.zone(db), msgs.utc_now())
        await main(bot, place, silent=silent, **{**dp.workflow_data, "actor": f"telegram:{place.chat}", "who": who,
                                                 "role": role, "clock": clock,
                                                 "gateways": await db.run(meta.gateways)})
    return panel


async def _fulfil(bot: Bot, db: Db, panel: Any) -> None:
    from awgbot.bot import restart
    try:
        await restart.fulfil(bot, db, panel)
    except Exception as e:                                       # noqa: BLE001 — обещание одноразовое, бот живёт
        log.warning("обещание перезапуска не исполнено до конца (%s)", _why(e))


def _aside(side: set[asyncio.Task[Any]], job: Awaitable[Any]) -> asyncio.Task[Any]:
    """Фоновая задача процесса; её сбой — строка журнала именем класса (в тексте исключения бывают данные), не
    «исключение не забрано» при сборке мусора."""
    name = getattr(job, "__qualname__", type(job).__name__)
    task = asyncio.ensure_future(job)
    side.add(task)

    def reaped(done: asyncio.Task[Any]) -> None:
        side.discard(done)
        if done.cancelled():
            return
        e = done.exception()
        if e is not None:
            log.warning("фоновая задача %s завершилась сбоем (%s)", name, type(e).__name__)
    task.add_done_callback(reaped)
    return task


def _last_name(port: Any) -> Callable[[], str]:
    """Имя своего бота для ссылок — последнее непустое: Telegram, на время переставший отвечать, не превращает
    ссылки в уведомлениях в текст (агенту `identity()` отдаёт как есть)."""
    last = [""]

    def name() -> str:
        got = port.identity().username
        if got:
            last[0] = got
        return got or last[0]
    return name


Steps = list[tuple[str, Callable[[], Awaitable[Any]], float]]


async def _steps(steps: Steps) -> None:
    """Шаги остановки по порядку, каждый со своим пределом: зависший или упавший не оставляет следующие без
    закрытия."""
    for name, step, limit in steps:
        try:
            await asyncio.wait_for(step(), limit)
        except asyncio.TimeoutError:
            log.warning("остановка: %s не завершилась за %s с — иду дальше", name, limit)
        except Exception as e:                                   # noqa: BLE001 — следующие шаги важнее причины
            log.warning("остановка: %s (%s) — иду дальше", name, type(e).__name__)


def _clip(text: str | None) -> str:
    return (text or "")[:FOUND_CUT]


def _deferred(stats: object) -> bool:
    """Итог прохода снимков просит повтора: часть правок отложена."""
    return isinstance(stats, dict) and int(stats.get("later") or 0) > 0


def _ticks(bot: Bot, db: Db, link: Link, panel: Any) -> list[Any]:
    """Суточные такты установки: выданное, снимки и «Скрыть» (с одним повтором отложенного), имена аккаунтов (без повтора)."""
    from awgbot.bot import issued, names, ticks
    from awgbot.bot.events import rcpt
    from awgbot.bot.lists.msgs import heal

    async def snaps(now: Any, tz: Any) -> dict[str, int]:
        # выданное — первым и своим делом: сбой правки ссылок не оставляет ключ в чате ещё на сутки
        left = await issued.sweep(bot, db, lambda b, place: panel(b, place, silent=True), now=now, tz=tz)
        stats = await heal.nightly(bot, db, now=now, tz=tz, admins=lambda: rcpt.admins(link))
        return {**stats, "later": stats["later"] + left}
    out = [ticks.Daily("listsnap", SNAP_AT, SNAP_SPREAD_S, SNAP_STARTUP, snaps, again=_deferred, retry=SNAP_RETRY)]
    out.append(names.tick(bot, link))
    return out


async def run(token: str, *, store: Path, conf: Path | None = None, sock: str = AGENT_SOCK,
              sessions: Sessions | None = None, show_main: ShowMain | None = None,
              stop: asyncio.Event | None = None, signals: bool = False,
              pause: tuple[float, float] = (timeouts.LOCAL_RETRY_FIRST, timeouts.LOCAL_RETRY_LAST),
              ride: float = timeouts.LOCAL_RIDE, step_s: float = STEP_S,
              now: Callable[[], float] = time.time) -> int:
    """Процесс бота в текущем цикле событий до остановки; ответ — код выхода. `stop` — остановка извне,
    `signals` — ставить её и на SIGTERM/SIGINT; `step_s` — предел шага остановки; `now` — часы имени
    отложенного файла базы."""
    loop = asyncio.get_running_loop()
    halt = stop if stop is not None else asyncio.Event()
    caught = (signal.SIGTERM, signal.SIGINT) if signals else ()
    for sig in caught:
        loop.add_signal_handler(sig, halt.set)
    try:
        try:
            db = open_store(store, now=now)
        except Refused as e:
            if e.why == "io":
                log.error("база бота %s не открылась (%s) — выхожу, юнит перезапустит", e.path, _clip(e.found))
                return 1
            log.error("база бота %s чужого вида (%s) — не открываю, бот не запущен", e.path,
                      _clip(e.found) or "без отметки")
            return 2
        return await _serve_store(token, db, conf=conf, sock=sock, sessions=sessions, show_main=show_main,
                                  halt=halt, pause=pause, ride=ride, step_s=step_s)
    finally:
        for sig in caught:
            loop.remove_signal_handler(sig)


async def _serve_store(token: str, db: Db, *, conf: Path | None, sock: str, sessions: Sessions | None,
                       show_main: ShowMain | None, halt: asyncio.Event, pause: tuple[float, float], ride: float,
                       step_s: float) -> int:
    # aiogram — только после хранилища: чужая база и отказ диска не стоят его импорта
    from awgbot.bot import api, display, routers, ticks
    from awgbot.bot.lists import msgs
    from awgbot.bot import restart
    from awgbot.bot.events import loop as events_loop
    from awgbot.bot.tg import alive, poll
    from awgbot.bot.tg import pace as tg_pace
    from awgbot.bot.tg import session as tg_session
    make: Sessions = sessions or tg_session.make
    loop = asyncio.get_running_loop()
    bot: Bot | None = None
    link: Link | None = None
    poller: poll.Poller | None = None
    mark: alive.Alive | None = None
    side: set[asyncio.Task[Any]] = set()

    def aside(job: Awaitable[Any]) -> None:
        _aside(side, job)

    async def background() -> None:
        for task in list(side):
            task.cancel()
        await asyncio.gather(*side, return_exceptions=True)
        if mark is not None:
            await mark.close()

    try:
        bot = _bot(token, make)
        info = await _or_halt(api.ask(bot), halt) if bot is not None else AdapterInfo(
            provider="telegram", bot_id=None, username="", name="", ok=False, why="refused")
        port = api.UiPort(loop, db=db, bot=bot.id if bot is not None else None, sessions=make)
        port.named(info)
        ui: Any = port
        link = Link(ui, path=sock, pause=pause, ride=ride)
        role = await _or_halt(_start(link), halt)
        if not role:
            return 1
        settings = link.of(settings_api.Api, "settings")
        slots = link.of(slots_api.Api, "slots")
        await _or_halt(_zone(settings, db), halt)
        await _or_halt(_gateways(slots, db), halt)
        gate: Any = None
        queue: events_loop.Loop | None = None
        panel: restart.Panel | None = None
        if bot is not None and info.why != "refused":
            dp = routers.make_dispatcher(role, link=link, port=ui, db=db, show_main=show_main)
            gate = dp["gate"]
            mark = alive.Alive(link, port)
            bot.session.middleware(mark)
            # учёт сообщений — до опроса: первое же сообщение со ссылкой на снимок или «Скрыть» получает запись
            msgs.attach(bot, db, spawn=aside)
            poller = poll.Poller(dp, bot, pause=pause)
            poller.start()
            if info.ok:
                aside(display.show(bot, db, display.read(conf or display.CONF_DIR), version.current(),
                                   info.bot_id))
            panel = _panel(dp, db, show_main)
            for daily in _ticks(bot, db, link, panel):
                aside(ticks.run(daily, zone=lambda: msgs.zone(db), now=msgs.utc_now))
            queue = events_loop.Loop(link, bot, db, pace=tg_pace.of(bot), forget=gate.forget,
                                     rezone=lambda: _zone(settings, db, strict=True), username=_last_name(port),
                                     now=msgs.utc_now, pause=pause, settle_s=step_s / 2)
            aside(queue.run())
        own = bot.id if bot is not None else None

        async def rezone() -> None:
            zoned = await _zone(settings, db)
            if (await _gateways(slots, db) or zoned) and gate is not None:
                gate.forget(None)                                # пояс или шлюзы сменились: вход перечитает их

        async def renewed() -> None:
            await rezone()
            if bot is not None and panel is not None:            # главная — по свежему поясу
                await _fulfil(bot, db, panel)

        def greeted() -> None:
            if queue is not None:
                queue.connected()
            aside(_pull(link, db, own))
            aside(renewed())

        link.on_connect(greeted)
        aside(_pull(link, db, own))                              # первый привет крюков не видел
        if bot is not None and panel is not None:
            aside(_fulfil(bot, db, panel))
        ended = asyncio.ensure_future(link.ended())
        halted = asyncio.ensure_future(halt.wait())
        await asyncio.wait({ended, halted}, return_when=asyncio.FIRST_COMPLETED)
        for one in (ended, halted):
            if not one.done():
                one.cancel()
        if halt.is_set():
            return 0
        return ended.result() if ended.done() and not ended.cancelled() else 1
    except _Halted:
        return 0
    finally:
        steps: Steps = []
        if poller is not None:
            polling = poller
            # обработчики ждут своего предела сами; шагу — с запасом, чтобы успеть снять не дошедших
            steps += [("poll", polling.stop, step_s), ("handlers", lambda: polling.settle(step_s), step_s * 2)]
        steps.append(("tasks", background, step_s))
        if link is not None:
            steps.append(("link", link.close, step_s))
        if bot is not None:
            steps.append(("session", bot.session.close, step_s))
        steps.append(("store", lambda: asyncio.to_thread(db.close), step_s))
        await _steps(steps)
        log.info("бот остановлен")


def _journal(stream: IO[str] | None = None) -> logging.Handler:
    """Журнал процесса: строки в stderr юнита; секреты токена скрывает форматтер во всей строке, с трассировкой."""
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.addFilter(reqlog.RequestFilter())
    handler.setFormatter(reqlog.RedactingFormatter("%(levelname)s %(name)s: %(message)s%(req)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    return handler


async def _serve(token: str, store: Path) -> int:
    # исполнитель — раньше первой нити: заменённый после неё стандартный остался бы со своей нитью
    asyncio.get_running_loop().set_default_executor(
        concurrent.futures.ThreadPoolExecutor(max_workers=THREADS, thread_name_prefix="awg-bot"))
    await asyncio.to_thread(hello.fingerprint)          # до остальной работы: отпечаток — кода в памяти, не на диске
    return await run(token, store=store, signals=True)


def main() -> int:
    _journal()
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        log.error("нет токена бота: %s в окружении юнита пуст — бот не запущен", TOKEN_ENV)
        return 2
    return asyncio.run(_serve(token, where(os.environ)))


__all__ = ["AGENT_CALLS", "STEP_S", "THREADS", "TOKEN_ENV", "main", "run"]
