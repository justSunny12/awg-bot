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
  `forget` — снаружи (сигнал перемены прав);
- с участником — `identity.seen` (имя и короткое имя из Telegram, адаптер — номер своего бота); его отказ
  показа не останавливает;
- незнакомцу (ролей нет) — только `/start` и `/code` (и `/start@имя`) словом `activation`: иначе активация
  невозможна; прочее — молча, без ответа даже нажатию: бот незнакомцу себя не выдаёт;
- в данные обновления: `actor`, `who`, `role`, `clock` (пояс — последний известный из хранилища).
Упавший обработчик и отказ агента вход разбирает сам (`errors.py`): агент не ответил — нажатию всплывашка,
сообщению строка не чаще раза в минуту на чат (иначе каждое сообщение — та же строка); диалог и хранилище
не трогаются.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone, tzinfo
from typing import Any, Awaitable, Callable, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import BaseMiddleware, Bot
from aiogram.dispatcher.event.bases import CancelHandler, SkipHandler
from aiogram.types import CallbackQuery, Chat, Message, TelegramObject, User

from awgbot.agent.access import api as access_api
from awgbot.agent.access.model import Who
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.identity import api as identity_api
from awgbot.bot import errors, show
from awgbot.bot.agent import Link, acting, pressed, written
from awgbot.bot.handlers import stale
from awgbot.bot.store import Db, meta
from awgbot.render.clock import Clock

log = logging.getLogger("awgbot.bot.middleware")

ADMIN: Final = "admin"
CLIENT: Final = "client"
INVITED: Final = show.INVITED
ACTIVATION: Final = "activation"          # незнакомец с командой активации
OPEN: Final = frozenset({"/start", "/code"})   # что незнакомцу отвечают
QUIET_S: Final = 60.0                     # «агент не отвечает» строкой — не чаще раза на чат
CACHE_CAP: Final = 4096                   # записей кэша `whoami`; поток незнакомцев не растит память без края

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]
Now = Callable[[], datetime]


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
    return event.text.split(maxsplit=1)[0].split("@", 1)[0] in OPEN


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Gate(BaseMiddleware):
    """Вход диспетчера. `link` — соединение с агентом, `port` — исполнитель порта интерфейса (номер своего
    бота — из его `identity`), `db` — хранилище показа, `show_main` — главная роли новым сообщением (для
    нажатия, у которого сменились права); `now`/`mono` — часы показа и счёт пауз."""

    def __init__(self, link: Link, port: telegram_api.Ui, db: Db, show_main: stale.ShowMain, *,
                 now: Now = _utc_now, mono: Callable[[], float] = time.monotonic) -> None:
        self._access: Final = link.of(access_api.Api, "access")
        self._identity: Final = link.of(identity_api.Api, "identity")
        self._port: Final = port
        self._db: Final = db
        self._main: Final = show_main
        self._now: Final = now
        self._mono: Final = mono
        self._who: dict[str, Who] = {}
        self._told: dict[int, float] = {}                      # чат → когда сказали «агент не отвечает»

    def forget(self, actor: str | None = None) -> None:
        """Сбросить кэш `whoami`: актора или всех (`None`)."""
        if actor is None:
            self._who.clear()
        else:
            self._who.pop(actor, None)

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        user: User | None = data.get("event_from_user")
        chat: Chat | None = data.get("event_chat")
        if user is None or not isinstance(event, (Message, CallbackQuery)):
            return None
        if chat is not None and chat.type != "private":
            return None
        actor = f"telegram:{user.id}"
        bot: Bot = data["bot"]
        number = self._number(bot)
        key = pressed(event.id) if isinstance(event, CallbackQuery) else written(number, event.chat.id, event.message_id)
        with acting(actor, key):
            try:
                who = await self._whoami(actor)
            except Exception as e:                             # noqa: BLE001 — разбор отказа ниже
                await self._refuse(event, data, actor, e)
                return None
            if who.participant is not None:
                await self._seen(user, number)
            role = route(who)
            if role is None:
                if not opening(event):
                    return None
                role = ACTIVATION
            try:
                data.update(actor=actor, who=who, role=role, clock=self._clock())
                return await handler(event, data)
            except (SkipHandler, CancelHandler):
                raise
            except Exception as e:                             # noqa: BLE001 — разбор отказа ниже
                await self._refuse(event, data, actor, e)
                return None

    def _number(self, bot: Bot) -> int:
        """Номер своего бота: из `getMe`; не прошёл — из токена (Telegram даёт его тем же числом)."""
        got = self._port.identity().bot_id
        return got if got is not None else bot.id

    async def _whoami(self, actor: str) -> Who:
        known = self._who.get(actor)
        if known is not None:
            return known
        who: Who = await self._access.whoami()
        if len(self._who) >= CACHE_CAP:
            self._who.pop(next(iter(self._who)))
        self._who[actor] = who
        return who

    async def _seen(self, user: User, number: int) -> None:
        label = (user.full_name or user.username or "").strip()[:128]
        handle = (user.username or "").strip()[:64]
        try:
            await self._identity.seen("telegram", str(user.id), label, handle, f"telegram:{number}")
        except Exception as e:                                 # noqa: BLE001 — отметка не важнее показа
            log.info("отметка «написал» не записана: %s", type(e).__name__)

    def _clock(self) -> Clock:
        name = meta.zone(self._db)
        tz: tzinfo = timezone.utc
        if name:
            try:
                tz = ZoneInfo(name)
            except (ZoneInfoNotFoundError, ValueError, OSError) as e:                 # имя без пояса в базе хоста — показ в UTC
                log.warning("пояс показа %r не найден (%s) — показ в UTC", name, type(e).__name__)
        return Clock(tz, self._now())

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
        data.setdefault("clock", self._clock())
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


__all__ = ["ACTIVATION", "ADMIN", "CLIENT", "Gate", "INVITED", "OPEN", "QUIET_S", "opening", "route"]
