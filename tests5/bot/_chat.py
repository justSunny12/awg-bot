"""Подставной Telegram для тестов показа: чаты с сообщениями (текст, кнопки) и ответы по правилам Bot API.

Настоящий `aiogram.Bot` поверх подставной сессии: помощники показа зовут те же методы, что в работе.
Правка того же текста и тех же кнопок — отказ «not modified», правка и удаление несуществующего —
отказ «not found», пачка удаления пропускает несуществующие и молча — неудаляемые (`stuck`, как сообщения
старше 48 ч), поштучное удаление неудаляемого — отказ. Отказ по заказу — `fail[метод]`
(очередь: строка — `TelegramBadRequest` с этим описанием, исключение — как есть, вызываемое — исключение по
запросу) или `refuse(метод, отказ, mid=…)` — только запросу о сообщении `mid`. Сообщение с подписью (фото,
файл) правится только правкой подписи, картинка — ещё и заменой; у богатого сообщения `text` чата — его HTML,
признак — `rich`, правка меняет и вид: обычное становится богатым и наоборот; дата ответа — `date` в момент отправки (правка её не двигает);
`when` — показания `clock` на каждый запрос (подставные часы темпа). Человек подписан именем и коротким
именем аккаунта своего чата (`sign`); не подписанный — «P» без короткого имени. Файл от человека — `sends`: сообщение
с документом, его `getFile` и скачивание по `file_path` отдают присланные байты; скачанное — `downloads`.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import AsyncGenerator, Callable
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError,
                                TelegramRetryAfter, TelegramServerError, TelegramUnauthorizedError)
from aiogram.types import CallbackQuery, File, InlineKeyboardMarkup, Message, Update

from awgbot.bot import show
from awgbot.bot.place import Place
from awgbot.bot.store import content
from awgbot.render.textfmt import rich as rich_text
from tests5.kit.tg import telegram_takes

BOT_ID = 42
TOKEN = f"{BOT_ID}:DUMMY"
WHEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
NOT_MODIFIED = "Bad Request: message is not modified: specified new message content and reply markup are exactly the same"
NOT_FOUND_EDIT = "Bad Request: message to edit not found"
NOT_FOUND_DELETE = "Bad Request: message to delete not found"
CANT_EDIT = "Bad Request: message can't be edited"
CANT_DELETE = "Bad Request: message can't be deleted"
ID_INVALID = "Bad Request: MESSAGE_ID_INVALID"
CHAT_NOT_FOUND = "Bad Request: chat not found"
NO_TEXT = "Bad Request: there is no text in the message to edit"
PARSE = "Bad Request: can't parse entities: unsupported start tag \"x\" at byte offset 0"
TOO_LONG = "Bad Request: MESSAGE_TOO_LONG"


def forbidden(m: Any) -> Exception:
    return TelegramForbiddenError(m, "Forbidden: bot was blocked by the user")


def flood(seconds: int) -> Callable[[Any], Exception]:
    return lambda m: TelegramRetryAfter(m, f"Too Many Requests: retry after {seconds}", seconds)


def network(m: Any) -> Exception:
    return TelegramNetworkError(m, "Request timeout error")


def server(m: Any) -> Exception:
    return TelegramServerError(m, "Bad Gateway")


def unauthorized(m: Any) -> Exception:
    return TelegramUnauthorizedError(m, "Unauthorized")


Refusal = str | Exception | Callable[[Any], Exception]


def _kb(markup: Any) -> InlineKeyboardMarkup | None:
    if isinstance(markup, InlineKeyboardMarkup) and markup.inline_keyboard:
        return markup
    return None


def _file(given: Any) -> str:
    """Номер файла картинки: названный — как есть, загруженный — по имени файла."""
    return given if isinstance(given, str) else f"up:{getattr(given, 'filename', None) or 'file'}"


class Tg(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.chats: dict[int, dict[int, dict[str, Any]]] = {}
        self.calls: list[tuple[str, Any]] = []
        self.toasts: list[str | None] = []
        self.fail: dict[str, list[Refusal]] = {}
        self.rules: list[tuple[str, int | None, Refusal]] = []
        self.stuck: set[tuple[int, int]] = set()          # (чат, номер) — Telegram не удаляет
        self.date = WHEN
        self.clock: Callable[[], float] = lambda: 0.0
        self.when: list[float] = []
        self.bot: Bot | None = None
        self.signs: dict[int, tuple[str, str]] = {}       # чат → (имя, короткое имя) аккаунта человека
        self._mid = 100
        self._upd = 0
        self.files: dict[str, bytes] = {}                 # file_path → байты файла, присланного человеком
        self.downloads: list[str] = []                    # скачанные file_path по порядку

    # ── чат ─────────────────────────────────────────────────────────────
    def post(self, chat: int, text: str = "x", markup: InlineKeyboardMarkup | None = None, *,
             mine: bool = True, caption: bool = False, rich: bool = False) -> int:
        self._mid += 1
        self.chats.setdefault(chat, {})[self._mid] = {"text": text, "kb": _kb(markup), "mine": mine,
                                                      "date": self.date, "caption": caption, "rich": rich}
        return self._mid

    def refuse(self, name: str, err: Refusal, *, mid: int | None = None, times: int = 1) -> None:
        """Следующие `times` запросов `name` (о сообщении `mid`, если назван) — отказ `err`."""
        self.rules += [(name, mid, err)] * times

    def alive(self, chat: int) -> list[int]:
        """Сообщения чата с кнопками — то, что человек ещё может нажать."""
        return [m for m, v in self.chats.get(chat, {}).items()
                if v["kb"] is not None or (v.get("rich") and rich_text.pressable(v["text"]))]

    def sign(self, chat: int, name: str, handle: str = "") -> None:
        """Подпись аккаунта человека в чате `chat`: имя и короткое имя (без «@»)."""
        self.signs[chat] = (name, handle)

    def person(self, chat: int) -> dict[str, Any]:
        """Отправитель-человек сообщений и нажатий чата — с подписью его аккаунта."""
        name, handle = self.signs.get(chat, ("P", ""))
        return {"id": chat, "is_bot": False, "first_name": name, **({"username": handle} if handle else {})}

    def has(self, chat: int, mid: int) -> bool:
        return mid in self.chats.get(chat, {})

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]

    def _msg(self, chat: int, mid: int) -> Message:
        v = self.chats[chat][mid]
        sender = {"id": BOT_ID, "is_bot": True, "first_name": "B"} if v["mine"] else self.person(chat)
        body = {"message_id": mid, "date": v.get("date", WHEN), "chat": {"id": chat, "type": "private"},
                "from": sender, "reply_markup": v["kb"]}
        if v.get("rich"):                                 # обычного текста у такого сообщения нет; блоки боту не нужны
            body["rich_message"] = {"blocks": []}
        elif v.get("document"):                           # файл без подписи: текста у сообщения нет
            body["document"] = v["document"]
        else:
            body["caption" if v.get("caption") else "text"] = v["text"]
        if v.get("photo"):
            body["photo"] = [{"file_id": v["photo"], "file_unique_id": "u" + v["photo"], "width": 1, "height": 1}]
        return Message.model_validate(body, context={"bot": self.bot})

    def says(self, chat: int, text: str = "t") -> Message:
        """Сообщение человека в чат."""
        return self._msg(chat, self.post(chat, text, mine=False))

    def sends(self, chat: int, name: str, data: bytes) -> Message:
        """Файл `name` с байтами `data` от человека в чат: размер в сообщении — настоящий, как его называет Telegram."""
        mid = self.post(chat, "", mine=False)
        fid = f"doc{mid}"
        self.files[f"documents/{fid}"] = data
        self.chats[chat][mid]["document"] = {"file_id": fid, "file_unique_id": "u" + fid, "file_name": name,
                                             "file_size": len(data)}
        return self._msg(chat, mid)

    def _cb(self, chat: int, mid: int, data: str) -> dict[str, Any]:
        msg = self._msg(chat, mid).model_dump(by_alias=True, exclude_none=True)
        return {"id": f"q{mid}", "from": self.person(chat),
                "chat_instance": "ci", "message": msg, "data": data}

    def press(self, chat: int, mid: int, data: str = "x") -> CallbackQuery:
        """Нажатие кнопки под сообщением mid."""
        return CallbackQuery.model_validate(self._cb(chat, mid, data), context={"bot": self.bot})

    def update(self, chat: int, mid: int, data: str) -> Update:
        self._upd += 1
        return Update.model_validate({"update_id": self._upd, "callback_query": self._cb(chat, mid, data)},
                                     context={"bot": self.bot})

    # ── Bot API ─────────────────────────────────────────────────────────
    async def make_request(self, bot: Bot, method: Any, timeout: int | None = None) -> Any:
        telegram_takes(method)
        name = method.__api_method__
        self.calls.append((name, method))
        self.when.append(self.clock())
        err: Refusal | None = None
        for i, (rule, mid, one) in enumerate(self.rules):
            if rule == name and (mid is None or getattr(method, "message_id", None) == mid):
                err = self.rules.pop(i)[2]
                break
        queue = self.fail.get(name)
        if err is None and queue:
            err = queue.pop(0)
        if err is not None:
            if isinstance(err, str):
                raise TelegramBadRequest(method, err)
            raise err if isinstance(err, Exception) else err(method)
        return getattr(self, "_" + name)(method)

    def _sendMessage(self, m: Any) -> Message:
        return self._msg(m.chat_id, self.post(m.chat_id, m.text, m.reply_markup))

    def _sendRichMessage(self, m: Any) -> Message:
        return self._msg(m.chat_id, self.post(m.chat_id, m.rich_message.html, m.reply_markup, rich=True))

    def _media(self, m: Any) -> Message:
        return self._msg(m.chat_id, self.post(m.chat_id, m.caption or "", m.reply_markup, caption=True))

    _sendDocument = _sendAnimation = _sendVideo = _media

    def _picture(self, chat: int, photo: Any, caption: str | None, markup: Any = None) -> Message:
        mid = self.post(chat, caption or "", markup, caption=True)
        self.chats[chat][mid]["photo"] = _file(photo)
        return self._msg(chat, mid)

    def _sendPhoto(self, m: Any) -> Message:
        return self._picture(m.chat_id, m.photo, m.caption, m.reply_markup)

    def _sendMediaGroup(self, m: Any) -> list[Message]:
        return [self._picture(m.chat_id, one.media, getattr(one, "caption", None)) for one in m.media]

    def _editMessageCaption(self, m: Any) -> Message:
        v = self._find(m, NOT_FOUND_EDIT)
        if v["text"] == (m.caption or "") and v["kb"] == _kb(m.reply_markup):
            raise TelegramBadRequest(m, NOT_MODIFIED)
        v.update(text=m.caption or "", kb=_kb(m.reply_markup))
        return self._msg(m.chat_id, m.message_id)

    def _editMessageMedia(self, m: Any) -> Message:
        """Картинка встаёт и на место картинки, и на место текста."""
        v = self._find(m, NOT_FOUND_EDIT)
        new = {"text": m.media.caption or "", "kb": _kb(m.reply_markup), "caption": True, "rich": False,
               "photo": _file(m.media.media)}
        if new == {k: v.get(k) for k in new}:
            raise TelegramBadRequest(m, NOT_MODIFIED)
        v.update(new)
        return self._msg(m.chat_id, m.message_id)

    def _editMessageText(self, m: Any) -> Message:
        v = self._find(m, NOT_FOUND_EDIT)
        if v.get("caption"):
            raise TelegramBadRequest(m, NO_TEXT)
        rich = m.rich_message is not None
        assert rich == (m.text is None), "у правки одно тело: обычное или богатое"
        new = {"text": m.rich_message.html if rich else m.text, "kb": _kb(m.reply_markup), "rich": rich}
        if new == {k: v.get(k) for k in new}:
            raise TelegramBadRequest(m, NOT_MODIFIED)
        v.update(new)
        return self._msg(m.chat_id, m.message_id)

    def _editMessageReplyMarkup(self, m: Any) -> Message:
        v = self._find(m, NOT_FOUND_EDIT)
        if v["kb"] == _kb(m.reply_markup):
            raise TelegramBadRequest(m, NOT_MODIFIED)
        v["kb"] = _kb(m.reply_markup)
        return self._msg(m.chat_id, m.message_id)

    def _deleteMessage(self, m: Any) -> bool:
        self._find(m, NOT_FOUND_DELETE)
        if (m.chat_id, m.message_id) in self.stuck:
            raise TelegramBadRequest(m, CANT_DELETE)
        del self.chats[m.chat_id][m.message_id]
        return True

    def _deleteMessages(self, m: Any) -> bool:
        for mid in m.message_ids:
            if (m.chat_id, mid) not in self.stuck:
                self.chats.get(m.chat_id, {}).pop(mid, None)
        return True

    def _answerCallbackQuery(self, m: Any) -> bool:
        self.toasts.append(m.text)
        return True

    def _getFile(self, m: Any) -> File:
        path = f"documents/{m.file_id}"
        if path not in self.files:
            raise TelegramBadRequest(m, "Bad Request: invalid file_id")
        return File(file_id=m.file_id, file_unique_id="u" + m.file_id, file_size=len(self.files[path]), file_path=path)

    def _find(self, m: Any, why: str) -> dict[str, Any]:
        v = self.chats.get(m.chat_id, {}).get(m.message_id)
        if v is None:
            raise TelegramBadRequest(m, why)
        return v

    async def stream_content(self, url: str, headers: dict[str, Any] | None = None, timeout: int = 30,
                             chunk_size: int = 65536, raise_for_status: bool = True) -> AsyncGenerator[bytes, None]:
        path = next((p for p in self.files if url.endswith("/" + p)), None)
        if path is None:
            raise NotImplementedError(f"файла {url.rsplit('/', 1)[-1]} человек не присылал")
        self.downloads.append(path)
        got = self.files[path]
        for i in range(0, len(got), chunk_size):
            yield got[i:i + chunk_size]

    async def close(self) -> None:
        return None


async def finish(tg: Any, db: Any, chat: int, text: str, markup: InlineKeyboardMarkup, *, issued: bool = False) -> int:
    """Выданное с выходом под ним — служебное и живое меню; `issued` — с секретом. Ответ — его номер."""
    message = tg.says(chat)
    return (await show.content_out(message, db, lambda: message.answer(text, reply_markup=markup), issued=issued)).message_id


async def service(tg: Any, db: Any, chat: int) -> int:
    """Служебное сообщение бота: уходит уборкой. Ответ — его номер."""
    mid: int = tg.post(chat, "q")
    await db.run(content.add, Place(chat), mid)
    return mid


def telegram() -> tuple[Bot, Tg]:
    tg = Tg()
    bot = Bot(TOKEN, session=tg)
    tg.bot = bot
    return bot, tg
