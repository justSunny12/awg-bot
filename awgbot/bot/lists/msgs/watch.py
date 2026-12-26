"""watch.py — часть пакета lists/msgs: посредник запросов сессии бота.

Видит SendMessage, SendRichMessage, EditMessageText, отправки с подписью (SendPhoto, SendDocument, SendAnimation, SendVideo),
EditMessageCaption, EditMessageMedia, EditMessageReplyMarkup и DeleteMessage (прочее пропускает без чтения базы); отказ Telegram
уходит наверх как есть. У правки текста или подписи обработчиком (не heal) отказ «не изменено» запись не трогает;
сообщения нет или править его нельзя (`_GONE`) — запись снимается и отпускает снимки: обработчик шлёт экран
заново новым сообщением, и его ссылки привязывают их; прочий отказ (разметка, длина, незнакомый 400) — сообщение
на месте, запись цела, строка журнала: снятая запись лишала бы его «Скрыть» и правок ссылок. Живым меню
присланное заново делает показ, не посредник. После удачного ответа:

  отправка / правка текста  — ссылки на снимки (`scan.keys`), клавиатура, кнопки в тексте → запись; привязалась новая ссылка → правка чата сейчас (`heal.heal_chat`: сообщения
                              с мёртвыми ключами — вытесненные);
  отправка / правка подписи — то же по подписи, и у текста, на место которого правкой встала картинка; запись с
                              признаком `cap` — правка и гашение идут editMessageCaption;
  правка клавиатуры         — `msgs.set_kb` (ключи и текст — прежние);
  удаление                  — запись и снимки сообщения прочь, без отметки.

Запись — только при разметке HTML (по умолчанию у бота); у богатого сообщения — его HTML. Сбой записи — строкой журнала: отправка уже
состоялась, ломать её нельзя. DeleteMessages (пачка) не учитывается: Telegram пропускает неудаляемые номера
молча — разберутся правка ссылки и такт. Альбом (SendMediaGroup) не учитывается: у него нет клавиатуры, а подпись
стоит у первого вложения из нескольких ответных сообщений. Момент отправки — `date` ответа Telegram: по нему
считается возраст «Скрыть».
"""
from __future__ import annotations

import logging
from datetime import tzinfo
from typing import TYPE_CHECKING, Any, Final

from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import (DeleteMessage, EditMessageCaption, EditMessageMedia, EditMessageReplyMarkup, EditMessageText,
                             Response, SendAnimation, SendDocument, SendMessage, SendPhoto, SendRichMessage, SendVideo,
                             TelegramMethod)
from aiogram.methods.base import TelegramType
from aiogram.types import Message

from awgbot.bot.store import Db, expiry, msgs
from awgbot.render.textfmt import rich

from . import OWN, Now, Spawn, heal, scan, zone

if TYPE_CHECKING:
    from aiogram import Bot

log = logging.getLogger(__name__)

_TEXT: Final = (SendMessage, SendRichMessage, EditMessageText)
_CAP: Final = (SendPhoto, SendDocument, SendAnimation, SendVideo, EditMessageCaption, EditMessageMedia)
_SENDS: Final = (SendMessage, SendRichMessage, SendPhoto, SendDocument, SendAnimation, SendVideo)
_EDITS: Final = (EditMessageText, EditMessageCaption, EditMessageMedia)
_SEEN: Final = _TEXT + _CAP + (EditMessageReplyMarkup, DeleteMessage)
# отказы правки, после которых сообщения нет или оно не правится никогда
_GONE: Final = ("message to edit not found", "message can't be edited", "message_id_invalid")
_SAME: Final = "message is not modified"


def _why(e: TelegramBadRequest) -> str:
    return (e.message or "").lower()


def _html(method: object) -> bool:
    """Разметка метода — HTML: не задана (`Default` — по умолчанию бота, у бота это HTML) или названа явно."""
    pm = getattr(method, "parse_mode", None)
    if pm is None or isinstance(pm, Default):
        return True
    return str(getattr(pm, "value", pm)).upper() == "HTML"


def _body(method: object) -> str:
    """Текст запроса: у замены картинки подпись лежит в ней самой, у богатого сообщения — его HTML."""
    body = getattr(method, "rich_message", None)
    if body is not None:
        return str(body.html or "")
    if isinstance(method, EditMessageMedia):
        return str(getattr(method.media, "caption", None) or "")
    return str(getattr(method, "caption" if isinstance(method, _CAP) else "text", None) or "")


def _edits(method: object) -> bool:
    return isinstance(method, _EDITS)


def _seen(method: object) -> bool:
    """Запрос — из учитываемых; проверкой без сужения типа: запрос уходит дальше тем же, каким пришёл."""
    return isinstance(method, _SEEN)


def _chat(method: object) -> int | None:
    # правка сообщения из встроенного режима идёт без чата, канал — по имени: таких записей у бота нет
    chat = getattr(method, "chat_id", None)
    return chat if isinstance(chat, int) and not isinstance(chat, bool) else None


class Watch(BaseRequestMiddleware):
    """Учёт сообщений бота после ответа Telegram (см. шапку модуля)."""

    def __init__(self, db: Db, *, spawn: Spawn, now: Now) -> None:
        self._db = db
        self._spawn = spawn
        self._now = now

    async def __call__(self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
                       method: TelegramMethod[TelegramType]) -> Response[TelegramType]:
        if not _seen(method):
            return await make_request(bot, method)
        try:
            result = await make_request(bot, method)
        except TelegramBadRequest as e:                          # отказ — наверх
            if _edits(method) and not OWN.get() and _SAME not in _why(e):
                await self._refused(method, e)
            raise
        if OWN.get():
            return result                                        # своя правка (heal): запись обновит он
        try:
            await self._after(bot, method, result)
        except Exception as e:                                   # noqa: BLE001 — отправка уже состоялась
            log.warning("lists: запись сообщения не обновлена: %s", type(e).__name__)
        return result

    def _sent(self, result: object) -> str:
        date = result.date if isinstance(result, Message) else None
        return expiry.iso(date if date is not None else self._now())

    async def _after(self, bot: Bot, method: object, result: Any) -> None:
        chat = _chat(method)
        if chat is None:
            return
        db = self._db
        now = self._now()
        if isinstance(method, DeleteMessage):
            keys = await db.run(msgs.forget, chat, int(method.message_id), True)
            if keys:
                log.info("lists: сообщение %d чата %d удалено — снимки %s сняты", int(method.message_id), chat, keys)
            return
        mid = int(result.message_id) if isinstance(result, Message) else int(getattr(method, "message_id", 0) or 0)
        if not mid:
            return
        kb = scan.kb_json(getattr(method, "reply_markup", None))
        if isinstance(method, _TEXT + _CAP):
            if not _html(method):
                return
            cap = isinstance(method, _CAP)
            # в базу — без текста с командой подключения шлюза: в ней ключ линка, а файл базы уезжает в снимок данных
            html = "" if scan.secret(_body(method)) else _body(method)
            keys = scan.keys(html)
            if isinstance(method, _SENDS) and not keys and not rich.pressable(html) and not scan.has_hide(kb):
                return                                           # причин нет — база не трогается
            sent = self._sent(result)
            bound = await db.run(msgs.put, chat, mid, sent, html, kb, keys, cap, now=now)
            if bound:
                await heal.heal_chat(bot, db, chat, now=now, tz=await zone(db), spawn=self._spawn)
            if isinstance(method, _EDITS):
                await self._hide_age(bot, chat, mid, sent, kb, now)   # отправка всегда свежая — проверка правке
            return
        if isinstance(method, EditMessageReplyMarkup):
            sent = self._sent(result)
            await db.run(msgs.set_kb, chat, mid, sent, kb, now=now)
            await self._hide_age(bot, chat, mid, sent, kb, now)

    async def _refused(self, method: object, e: TelegramBadRequest) -> None:
        """Правку экрана отклонил Telegram: обработчик пришлёт экран заново новым сообщением. Сообщения нет или оно
        не правится — запись прежнего снимается, снимки отпущены (не сняты: их привяжет новое сообщение); прочий
        отказ — сообщение на месте, запись цела."""
        chat, mid = _chat(method), int(getattr(method, "message_id", 0) or 0)
        if chat is None or not mid:
            return
        gone = any(m in _why(e) for m in _GONE)
        try:
            rec = await self._db.run(msgs.get, chat, mid)
            if rec is not None and gone:
                await self._db.run(msgs.forget, chat, mid, False)
        except Exception as err:                                 # noqa: BLE001 — отказ уже уходит наверх
            log.warning("lists: запись сообщения %d чата %d не снята после отказа правки: %s", mid, chat,
                        type(err).__name__)
            return
        if rec is None:
            return
        # только класс: описание отказа может нести текст сообщения
        log.info("lists: сообщение %d чата %d — правка отклонена (%s): %s", mid, chat, type(e).__name__,
                 ("запись снята, снимки %s отпущены" if gone else
                  "сообщение на месте — запись цела, снимки %s при нём") % list(rec.keys))

    async def _hide_age(self, bot: Bot, chat: int, mid: int, sent: str, kb: str, now: Any) -> None:
        """«Скрыть» поставили правкой на старое сообщение (след на меню трёхдневной давности, «⬅️ В меню» на итоге
        спустя выходные): кнопка, которую такт не успеет снять до предела удаления, в чате не стоит — снять сразу
        той же задачей. Моложе — стоит до такта, как у всех."""
        if not scan.has_hide(kb):
            return
        tz: tzinfo = await zone(self._db)
        if expiry.hide_hopeless(sent, now=now, tz=tz):
            await heal.heal_one(bot, self._db, chat, mid, now=now, tz=tz, in_action=True, spawn=self._spawn)


__all__ = ["Watch"]
