"""send.py — отправка доставки событий в Telegram: сообщение, правка, документы; исход — кодом `Sent`.

Одна точка выхода сообщений доставки наружу (обработчики экранов её не обязаны брать). Перед каждым запросом, в
том числе повтором, — место в едином темпе процесса (`pace.turn`). Ответ 429 с паузой до `RETRY_AFTER_CAP`
ждётся на месте и запрос повторяется один раз: дольше ждать внутри окна доставки — держать место окна минутами;
длинная пауза и второй 429 отдаются вызывающему (`later`), повтор — за ним.

Классы исходов разделяют то, что вызывающий решает по-разному: `network` — Telegram недоступен, событие ждёт
дальше; `other` — Telegram ответил и отказал этому чату или файлу, повтор того же не поможет; `markup` — не
разобрал разметку текста, повторить можно запасной строкой; `gone` — править нечего; `same` — правка без
изменений, это успех. Неизвестное исключение — не исход, а ошибка кода: оно не глотается.

В журнал идут метод, чат, имя класса исключения и исход — не текст ответа Telegram и не его причина: в причине
сетевой ошибки адрес запроса с токеном (как в `session.py`), в тексте ответа — куски отправленного.
"""
from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from aiogram import Bot
from aiogram.exceptions import (
    ClientDecodeError,
    TelegramAPIError,
    TelegramBadRequest,
    TelegramEntityTooLarge,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.types import InlineKeyboardMarkup, InputFile, Message

from awgbot.bot.place import Place

from . import body, pictures, refusals
from .pace import NET_HIGH_S, Backoff, Pace

log = logging.getLogger("awgbot.bot.tg")

RETRY_AFTER_CAP: Final = 30     # пауза 429, которую ждём на месте; дольше — повтор за вызывающим
PERSIST_TRIES: Final = 4        # попыток сообщения, которое нельзя потерять: с отступами — около минуты

Outcome = Literal["ok", "same", "gone", "other", "markup", "network", "later"]

# превью ссылок в уведомлениях не нужно — как у экранов бота

# отказы 400 по описанию (`refusals`): текст описания у Telegram стабилен годами, кода у этих отказов нет
_SAME: Final = (refusals.SAME,)
_GONE: Final = (refusals.EDIT_GONE, refusals.NOT_EDITABLE, refusals.BAD_ID)
_MARKUP: Final = ("can't parse entities",)
# отказы 403, которые повтором не лечатся; прочие (человек ещё не начинал разговор с ботом) пройдут, когда он его начнёт
_BLOCKED: Final = ("bot was blocked by the user", "user is deactivated")

# Telegram недоступен или отказал всему боту, а не чату: событие должно ждать, а не пропасть, а срочное уходит
# письмом агента. 401 и 404 у метода — токен не принят (так отвечает Bot API отозванному токену): ни один чат
# сейчас не получит ничего; отказа чату у Bot API с этими кодами нет — такие отказы 400 и 403
_UNREACHED: Final = (TelegramServerError, TelegramUnauthorizedError, TelegramNotFound, OSError)

# ответ, который aiogram не разобрал, — два случая под одним классом, различимы только текстом aiogram. Тело не
# JSON (страница 502 фронта перед Bot API) — Telegram не ответил, это сеть. JSON верный, но модель aiogram его не
# приняла — Telegram ответил, и на ответ 2xx сообщение уже в чате: повтор дал бы дубль, и так без конца. Сравнение
# точное и только со вторым текстом: незнакомый текст будущей aiogram остаётся сетью, как прежде весь класс
_UNACCEPTED: Final = "Failed to deserialize object"


@dataclass(frozen=True)
class Sent:
    """Исход запроса: `message` — номер сообщения при `ok` (None — неизвестен или исход иной); `retry_after` —
    пауза Telegram в секундах при `later`; `blocked` — отказ `other`, потому что человек заблокировал бота или
    удалил аккаунт."""
    outcome: Outcome
    message: int | None = None
    retry_after: int | None = None
    blocked: bool = False

    @property
    def done(self) -> bool:
        """Сообщение в чате такое, как просили."""
        return self.outcome in ("ok", "same")


def _has(e: TelegramAPIError, marks: Sequence[str]) -> bool:
    text = (e.message or "").lower()
    return any(m in text for m in marks)


def _refused(e: BaseException) -> Outcome:
    # проверка подклассов раньше родителей: «слишком большой файл» у aiogram — подкласс сетевой ошибки
    if isinstance(e, TelegramEntityTooLarge):
        return "other"
    if isinstance(e, ClientDecodeError):
        return "other" if e.message == _UNACCEPTED else "network"
    if isinstance(e, (TelegramNetworkError, *_UNREACHED)):
        return "network"
    if isinstance(e, TelegramBadRequest):
        if _has(e, _SAME):
            return "same"
        if _has(e, _GONE):
            return "gone"
        if _has(e, _MARKUP):
            return "markup"
    return "other"


_CAUGHT: Final = (TelegramAPIError, ClientDecodeError, OSError)


async def _request(pace: Pace, chat: int, method: str,
                   call: Callable[[], Awaitable[Any]]) -> tuple[Any, Sent | None]:
    """Запрос в темпе с правилом 429: ответ и None либо None и исход отказа."""
    for attempt in (1, 2):
        await pace.turn(chat)
        try:
            return await call(), None
        except TelegramRetryAfter as e:
            wait = max(0, int(e.retry_after or 0))
            if attempt == 2 or wait > RETRY_AFTER_CAP:
                log.warning("Bot API %s, чат %d: Telegram просит паузу %d с — повтор за доставкой",
                            method, chat, wait)
                return None, Sent("later", retry_after=wait)
            log.warning("Bot API %s, чат %d: Telegram просит паузу %d с — жду и повторяю", method, chat, wait)
            await pace.sleep(wait)
        except _CAUGHT as e:
            outcome = _refused(e)
            if outcome != "same":
                log.info("Bot API %s, чат %d: %s — %s", method, chat, type(e).__name__, outcome)
            return None, Sent(outcome, blocked=isinstance(e, TelegramForbiddenError) and _has(e, _BLOCKED))
    raise AssertionError("unreachable")


def _number(result: Any, fallback: int | None) -> int | None:
    return result.message_id if isinstance(result, Message) else fallback


async def send(bot: Bot, place: Place, text: str, markup: InlineKeyboardMarkup | None, *,
               silent: bool, pace: Pace) -> Sent:
    """Новое сообщение на место `place`; `silent` — без звука, как решила очередь (сам `send` звук не выбирает)."""
    result, refused = await _request(pace, place.chat, "sendMessage", lambda: body.send(
        bot, place, text, markup, silent=silent))
    return refused or Sent("ok", message=_number(result, None))


async def persist(bot: Bot, place: Place, text: str, markup: InlineKeyboardMarkup | None, *, pace: Pace) -> Sent:
    """Сообщение, которое второй раз не собрать (код, показанный один раз): Telegram недоступен или просит паузу —
    повтор с отступом, до `PERSIST_TRIES` попыток. Повтор после потерянного ответа может дать второе такое же
    сообщение — это лучше, чем ни одного. Отказ самого чата — без повторов."""
    backoff = Backoff()
    left = PERSIST_TRIES
    while True:
        sent = await send(bot, place, text, markup, silent=False, pace=pace)
        left -= 1
        if sent.outcome not in ("network", "later") or not left:
            return sent
        await pace.sleep(min(NET_HIGH_S, backoff.after(sent)))


async def edit(bot: Bot, chat: int, message: int, text: str, markup: InlineKeyboardMarkup | None, *,
               pace: Pace) -> Sent:
    """Правка текста сообщения `message`; «без изменений» — `same`, сообщения нет или править нельзя — `gone`."""
    result, refused = await _request(pace, chat, "editMessageText", lambda: body.edit(
        bot, chat, message, text, markup))
    return refused or Sent("ok", message=_number(result, message))


async def settle(bot: Bot, place: Place, message: int | None, text: str, markup: InlineKeyboardMarkup | None, *,
                 pace: Pace) -> None:
    """Итог действия в сообщение его хода `message`; хода нет (не ушёл) или он не правится — новым сообщением с повторами
    (`persist`): действие исполнено, и промолчать о нём нельзя."""
    if message is None or not (await edit(bot, place.chat, message, text, markup, pace=pace)).done:
        await persist(bot, place, text, markup, pace=pace)


async def photos(bot: Bot, place: Place, given: Sequence[pictures.Photo], caption: str, *,
                 silent: bool, pace: Pace) -> Sent:
    """Картинки одним сообщением (альбомом, если их несколько) с подписью; номер при `ok` — первой. Альбом доходит
    целиком или не доходит вовсе."""
    result, refused = await _request(pace, place.chat, "sendPhoto" if len(given) == 1 else "sendMediaGroup",
                                     lambda: pictures.post(bot, place, given, caption, silent=silent))
    return refused or Sent("ok", message=_number(result[0], None))


_WORSE: Final[dict[str, int]] = {"network": 2, "markup": 1}


async def documents(bot: Bot, place: Place, files: Sequence[InputFile], caption: str, *,
                    silent: bool, pace: Pace) -> Sent:
    """Файлы на место `place` по одному, подпись — у каждого (как резервная копия 4.2.0). Дошёл хоть один — `ok` с номером
    первого дошедшего; ни одного — худший отказ: сеть (событие ждёт), затем прочее. Пауза Telegram (`later`)
    прекращает перебор: следующий файл попал бы под тот же запрет и продлил его; итог — `ok`, если что-то уже
    дошло, иначе этот `later`.

    Файлы должны читаться повторно (`BufferedInputFile`, `FSInputFile`): запрос того же файла повторяется — после
    паузы 429 на месте и в следующем круге цикла."""
    first: int | None = None
    delivered = False
    worst: Sent | None = None
    for file in files:
        result, refused = await _request(pace, place.chat, "sendDocument", functools.partial(
            bot.send_document, place.chat, file, message_thread_id=place.thread, caption=caption or None,
            disable_notification=silent))
        if refused is None:
            if not delivered:
                first = _number(result, None)
            delivered = True
            continue
        if refused.outcome == "later":
            return Sent("ok", message=first) if delivered else refused
        if worst is None or _WORSE.get(refused.outcome, 0) > _WORSE.get(worst.outcome, 0):
            worst = refused
    if delivered:
        return Sent("ok", message=first)
    return worst or Sent("other")


__all__ = ["RETRY_AFTER_CAP", "Outcome", "PERSIST_TRIES", "Sent", "documents", "edit", "persist", "photos", "send",
           "settle"]
