"""middleware.py — вход: кто пишет и что ему можно увидеть.

Стоит снаружи диспетчера (`outer_middleware` сообщений и нажатий), до фильтров маршрутов: они читают слово
роли, которое кладёт вход. Решения «можно ли» у входа нет — кто человек, говорит агент (`access.whoami`); вход
сводит ответ к слову маршрута (`route`) и выбирает, что человеку показать.

Порядок на обновление:
- нет пользователя, не личный чат — молча: экраны и файлы в группы и каналы не ходят;
- актор `telegram:<id>` и ключ обновления (`pressed`/`written`) — контекстом `acting` на всё обновление,
  вместе с разбором отказа: вызов агента вне `acting` агент отвергает, а ключи действий обработчика и его
  отказа идут одним счётом;
- `whoami` — из кэша на актора до сброса: отказ `denied` любого вызова обновления сбрасывает запись актора,
  `forget` — снаружи (сигнал перемены прав) и на каждом привете соединения (без связи права могли смениться);
  обновление со словом `activation` — после обработки (активация меняет роль); `seen` ответил «привязки нет»
  или `denied` — к следующему обновлению. Ответ, пришедший после сброса, в кэш не ложится (счёт поколений):
  иначе права, снятые посреди вызова, вернулись бы из кэша;
- со словом маршрута и участником — `identity.seen` (имя и короткое имя из Telegram, адаптер — номер своего
  бота); его отказ показа не останавливает;
- незнакомцу (ролей нет) — только `/start` и `/code` (и `/start@имя`) словом `activation`: иначе активация
  невозможна; прочее — молча, без ответа даже нажатию: бот незнакомцу себя не выдаёт;
- в данные обновления: `actor`, `who`, `role`, `clock` (пояс — последний известный из хранилища: читается
  раз и держится в памяти до `forget(None)`; кому даты рисует Telegram — по роли, `clock_for`), `gateways`
  (признак вкладки «🛰» в панели — оттуда же и так же: агент ради него на показ не читается), `arrows`
  (показывать ли администратору ↑ и ↓ у трафика — тоже из хранилища и так же; пишет её бот сам и сбрасывает память);
- нажатие без доступного сообщения до обработчика не идёт — экраны разбирают сообщение под кнопкой, а его нет.
  Под недоступным (Bot API не достал его ни из кэша, ни из Telegram) — сообщение уже удалено, новое меню, если
  нужно, уже есть: только снять спиннер. Вовсе без сообщения — как устаревшей кнопке (`stale.answer_stale`).
Нажатие, на которое за `ANSWER_S` никто не ответил, вход отвечает сам («Выполняю…»): Telegram принимает ответ до
10 секунд, к 15-й отвергает, а действие может идти дольше. Кто ответил первым — обработчик или сторож, — знает
`tg/answers`; второго ответа после первого не уходит, исход тогда говорится без нажатия (`show.tell`). Сторож
снимается с концом обработки, его сбой обработчику не мешает.
Упавший обработчик и отказ агента вход разбирает сам (`errors.py`): агент не ответил — нажатию всплывашка,
сообщению строка не чаще раза в минуту на чат (иначе каждое сообщение — та же строка); диалог и хранилище
не трогаются. Агент не ответил на `whoami` того, кого нет в кэше, — строка только команде активации
(прочий текст — молча: бот незнакомцу себя не выдаёт); нажатию — всплывашка (кнопки видели только знакомые).
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import time
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Awaitable, Callable, Final, Mapping

from aiogram import BaseMiddleware, Bot
from aiogram.dispatcher.event.bases import CancelHandler, SkipHandler
from aiogram.types import CallbackQuery, Chat, InaccessibleMessage, Message, TelegramObject, User

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.identity import api as identity_api
from awgbot.bot import errors, presses, show
from awgbot.bot.agent import Link, acting, pressed, written
from awgbot.bot.handlers import stale
from awgbot.bot.store import Db, meta
from awgbot.bot.tg import answers
from awgbot.common.clock import show_zone
from awgbot.render import chat as chat_words
from awgbot.render.clock import Clock

log = logging.getLogger("awgbot.bot.middleware")

ADMIN: Final = "admin"
CLIENT: Final = "client"
INVITED: Final = show.INVITED
ACTIVATION: Final = "activation"          # незнакомец с командой активации
OPEN: Final = frozenset({"/start", "/code"})   # что незнакомцу отвечают
QUIET_S: Final = 60.0                     # «агент не отвечает» строкой — не чаще раза на чат
ANSWER_S: Final = 7.0                     # сторож ответа: Telegram принимает 10 с — запас на сеть и сам ответ
ARROWS: Final = "arrows"                  # имя признака «↑ и ↓ у трафика» в данных обновления
CACHE_CAP: Final = 4096                   # записей кэша `whoami`; поток незнакомцев не растит память без края
# запасной пояс показа — своим объектом: «UTC+0» и «UTC-00:00» дают `timezone.utc` (в CPython нулевое
# смещение без имени — тот же объект), и по нему одному не отличить «не найден» от найденного нуля
_UNKNOWN: Final = timezone(timedelta(0), "UTC")

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]
Now = Callable[[], datetime]
Wait = Callable[[float], Awaitable[None]]


def route(who: Who) -> str | None:
    """Слово маршрута по ответу агента; `None` — незнакомец. Пользователь — только с активным своим
    профилем; держатель переданных устройств без своего — `invited`."""
    if "admin" in who.roles:
        return ADMIN
    if "user" in who.roles and who.state == "active":
        return CLIENT
    if "holder" in who.roles:
        return INVITED
    return None


def opening(event: TelegramObject) -> bool:
    """Команда активации: `/start`, `/code`, в том числе `/start@имя` (так шлют некоторые клиенты)."""
    if not isinstance(event, Message) or not event.text:
        return False
    return (event.text.split(maxsplit=1) or [""])[0].split("@", 1)[0] in OPEN


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def clock_for(role: str, tz: tzinfo, now: datetime) -> Clock:
    """Часы показа события роли — единственное место, где решается, кому даты рисует сам Telegram: всем, кроме
    администратора, — в их поясе; администратору — в поясе сервера: он в нём вводит и по нему расписания."""
    return Clock(tz, now, viewer=role != ADMIN)


def arrows_of(data: Mapping[str, Any]) -> bool:
    """Признак «↑ и ↓ у трафика» данных обновления; показ без данных входа — выключен."""
    return bool(data.get(ARROWS))


def gateways_of(data: Mapping[str, Any]) -> bool:
    """Признак вкладки «🛰» данных обновления (`bot/gateways/present.py`): экран берёт его отсюда, а не считает сам —
    иначе вкладка на соседних экранах появлялась бы и пропадала; показ без данных входа — вкладки нет."""
    return bool(data.get("gateways"))


def _stored(db: Db) -> tuple[str | None, bool, bool]:
    return meta.zone(db), meta.gateways(db), meta.arrows(db)


class Gate(BaseMiddleware):
    """Вход диспетчера. `link` — соединение с агентом, `port` — исполнитель порта интерфейса (номер своего
    бота — из его `identity`), `db` — хранилище показа, `show_main` — главная роли новым сообщением в чат
    (для нажатия, у которого сменились права или нет сообщения); `now`/`mono` — часы показа и счёт пауз, `wait` —
    пауза сторожа ответа.
    Нажатие под недоступным сообщением — только пустой ответ: сообщение уже удалено, новое меню, если нужно,
    уже есть — его показ и стёр прежнее."""

    def __init__(self, link: Link, port: telegram_api.Ui, db: Db, show_main: stale.ShowMain, *,
                 now: Now = _utc_now, mono: Callable[[], float] = time.monotonic, wait: Wait = asyncio.sleep) -> None:
        self._access: Final = link.of(access_api.Api, "access")
        self._identity: Final = link.of(identity_api.Api, "identity")
        self._port: Final = port
        self._db: Final = db
        self._main: Final = show_main
        self._now: Final = now
        self._mono: Final = mono
        self._wait: Final = wait
        self._said: set[asyncio.Task[None]] = set()           # ушедшие «Выполняю…»: снятие сторожа их не обрывает
        self._who: dict[str, Who] = {}
        self._gen = 0                                          # сбросы кэша: ответ старого поколения не кладётся
        self._tz: tzinfo | None = None                         # пояс показа; None — перечитать из хранилища
        self._gw: bool | None = None                           # вкладка «🛰» в панели; None — перечитать вместе с поясом
        self._arrows: bool | None = None                       # ↑ и ↓ у трафика; None — перечитать вместе с поясом
        self._zones: dict[str, tzinfo] = {}                    # имя пояса → пояс (не найден — UTC), раз на имя
        self._told: dict[int, float] = {}                      # чат → когда сказали «агент не отвечает»
        link.on_connect(lambda: self.forget(None))

    def forget(self, actor: str | None = None) -> None:
        """Сбросить кэш `whoami`: актора или всех (`None`, вместе с поясом показа, признаком вкладки «🛰» и ↑ и ↓)."""
        self._gen += 1
        if actor is None:
            self._who.clear()
            self._tz = self._gw = self._arrows = None
        else:
            self._who.pop(actor, None)

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        user: User | None = data.get("event_from_user")
        chat: Chat | None = data.get("event_chat")
        if user is None or not isinstance(event, (Message, CallbackQuery)):
            return None
        if chat is not None and chat.type != "private":
            return None
        answers.arrived(event)
        actor = f"telegram:{user.id}"
        bot: Bot = data["bot"]
        number = self._number(bot)
        key = pressed(event.id) if isinstance(event, CallbackQuery) else written(number, event.chat.id, event.message_id)
        # отметка — с прихода, до первого чтения: порядок нажатий под одним сообщением — порядок их прихода
        mark = presses.running(event) if isinstance(event, CallbackQuery) else contextlib.nullcontext()
        # учёт ответа — и на разбор отказа: его всплывашка после сторожа была бы вторым ответом
        once = answers.track(event) if isinstance(event, CallbackQuery) else contextlib.nullcontext()
        watch: asyncio.Task[None] | None = None
        with acting(actor, key), mark, once:
            try:
                who = await self._whoami(actor)
            except Exception as e:                             # noqa: BLE001 — разбор отказа ниже
                if errors.kind_of(e) == "agent" and isinstance(event, Message) and not opening(event):
                    errors.note(e, "agent")                    # незнакомец ли это — не узнать: молча
                    return None
                await self._refuse(event, data, actor, e)
                return None
            role = route(who)
            if role is not None and who.participant is not None:
                await self._seen(user, number, actor)
            if role is None:
                if not opening(event):
                    return None
                role = ACTIVATION
            try:
                data.update(actor=actor, who=who, role=role, **await self._marks(role))
                if isinstance(event, CallbackQuery) and isinstance(event.message, InaccessibleMessage):
                    try:
                        await event.answer()
                    except Exception:                          # noqa: BLE001 — снять спиннер не вышло: и так уйдёт
                        pass
                    return None
                if isinstance(event, CallbackQuery) and event.message is None:
                    await stale.answer_stale(event, self._main, **data)
                    return None
                if isinstance(event, CallbackQuery):
                    answers.guard(bot.session)
                    watch = asyncio.ensure_future(self._watch(event))
                return await handler(event, data)
            except (SkipHandler, CancelHandler):
                raise
            except Exception as e:                             # noqa: BLE001 — разбор отказа ниже
                await self._refuse(event, data, actor, e)
                return None
            finally:
                if watch is not None:
                    watch.cancel()
                if role == ACTIVATION:                         # активация меняет роль: следующее — по новому ответу
                    self.forget(actor)

    async def _watch(self, cb: CallbackQuery) -> None:
        """Сторож ответа: за `ANSWER_S` никто не ответил — «Выполняю…». Ответ — отдельной задачей: обработка,
        кончившаяся сразу после, снимает сторожа, а не уже взятый ответ."""
        await self._wait(ANSWER_S)
        if answers.take(cb.id):
            task = asyncio.ensure_future(self._working(cb))
            self._said.add(task)
            task.add_done_callback(self._said.discard)

    @staticmethod
    async def _working(cb: CallbackQuery) -> None:
        try:
            await cb.answer(chat_words.WORKING)
        except Exception as e:                                 # noqa: BLE001 — сторож не важнее действия
            log.info("ответ сторожа на нажатие не ушёл: %s", type(e).__name__)

    def _number(self, bot: Bot) -> int:
        """Номер своего бота: из `getMe`; не прошёл — из токена (Telegram даёт его тем же числом)."""
        got = self._port.identity().bot_id
        return got if got is not None else bot.id

    async def _whoami(self, actor: str) -> Who:
        known = self._who.get(actor)
        if known is None:
            gen = self._gen
            known = await self._access.whoami()
            if gen == self._gen:                               # сброс посреди вызова: ответ мог устареть
                if len(self._who) >= CACHE_CAP:
                    self._who.pop(next(iter(self._who)))
                self._who[actor] = known
        # списки ответа — свои у каждого обновления: правка одного обработчика не доходит до кэша
        return dataclasses.replace(known, roles=list(known.roles), held=list(known.held))

    async def _seen(self, user: User, number: int, actor: str) -> None:
        label = (user.full_name or user.username or "").strip()[:128]
        handle = (user.username or "").strip()[:64]
        try:
            bound = await self._identity.seen("telegram", str(user.id), label, handle, f"telegram:{number}")
        except Exception as e:                                 # noqa: BLE001 — отметка не важнее показа
            log.info("отметка «написал» не записана: %s", type(e).__name__)
            bound = errors.kind_of(e) != "denied"
        if not bound:                                          # привязки нет или чужая: права уже другие
            self.forget(actor)

    async def _marks(self, role: str) -> dict[str, Any]:
        """`clock`, `gateways` и `arrows` обновления: из памяти, после сброса — из хранилища одним заходом."""
        tz, gw, up = self._tz, self._gw, self._arrows
        if tz is None or gw is None or up is None:
            gen = self._gen
            name, gw, up = await self._db.run(_stored)
            tz = self._zone(name)
            if gen == self._gen:                               # сброс посреди чтения — этот ответ не держать
                self._tz, self._gw, self._arrows = tz, gw, up
        return {"clock": clock_for(role, tz, self._now()), "gateways": gw, ARROWS: up}

    def _zone(self, name: str | None) -> tzinfo:
        if not name:
            return timezone.utc
        known = self._zones.get(name)
        if known is not None:
            return known
        # имя базы поясов или «UTC±Ч[:ММ]», как у установки; не разобрать — показ в UTC
        tz = show_zone(name, _UNKNOWN)
        if tz is _UNKNOWN:
            log.warning("пояс показа %r не найден — показ в UTC", name)
        if len(self._zones) >= CACHE_CAP:
            self._zones.clear()
        self._zones[name] = tz
        return tz

    async def _refuse(self, event: Message | CallbackQuery, data: dict[str, Any], actor: str,
                      e: BaseException) -> None:
        kind = errors.kind_of(e)
        errors.note(e, kind)
        if kind == "denied":
            self.forget(actor)
            if isinstance(event, CallbackQuery) and await self._renew(event, data, actor):
                return
        elif kind == "agent" and isinstance(event, Message) and not self._may_tell(event.chat.id):
            return
        await errors.say(event, kind)

    async def _renew(self, cb: CallbackQuery, data: dict[str, Any], actor: str) -> bool:
        """Нажатие, у которого сменились права, — как устаревшая кнопка: главная роли новым сообщением по
        новому ответу агента. Человек стал незнакомцем или агент не ответил — `False` (просто «нельзя»)."""
        try:
            who = await self._whoami(actor)
        except Exception as e:                                 # noqa: BLE001 — останется «нельзя»
            log.info("права после отказа не перечитаны: %s", type(e).__name__)
            return False
        role = route(who)
        if role is None:
            return False
        data.update(actor=actor, who=who, role=role)
        marks = await self._marks(role)
        if "clock" in data:                                    # момент обновления — прежний, роль — новая
            marks["clock"] = clock_for(role, data["clock"].tz, data["clock"].now)
        data.update(marks)
        try:
            await stale.answer_stale(cb, self._main, **data)
        except Exception as e:                                 # noqa: BLE001 — колбэк уже отвечен, главная не ушла
            log.warning("главная после смены прав не показана: %s", type(e).__name__)
        return True

    def _may_tell(self, chat: int) -> bool:
        now = self._mono()
        last = self._told.get(chat)
        if last is not None and now - last < QUIET_S:
            return False
        if len(self._told) >= CACHE_CAP:
            self._told = {c: t for c, t in self._told.items() if now - t < QUIET_S}
        self._told[chat] = now
        return True


__all__ = ["ACTIVATION", "ADMIN", "ANSWER_S", "ARROWS", "CLIENT", "Gate", "INVITED", "OPEN", "QUIET_S", "arrows_of",
           "clock_for", "gateways_of", "opening", "route"]
