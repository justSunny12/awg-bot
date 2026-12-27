"""answers.py — ответ на нажатие: один, и кто его дал, знает только это место.

Telegram принимает ответ на нажатие до 10 секунд, к 15-й отвергает. Второй ответ на то же нажатие API принимает,
но человек его не видит никогда — успех вызова ничего не доказывает. Поэтому ответ берётся один раз: нажатие на
учёте (`track`, его ставит вход на всё время обработки) отвечает тот, кто первым взял ответ (`take`) или первым
его отправил; прочие ответы на то же нажатие сюда доходят и дальше не идут (`Guard` — посредник запросов сессии).
Нажатие не на учёте (вне входа) — как прежде: ответ его единственный.

Окно отказа, пришедшее, когда ответ уже потрачен (сторож сказал «Выполняю…», а отказ соседа приходит позже, — вызов
пережидает до 10 с, применение дольше), не пропадает: оно уходит в тот же чат сообщением «⚠️ …» со «Скрыть», один
раз на нажатие (`late`). Это сообщение не меню и экранов не трогает. Устаревшая кнопка и повтор доставки — молча,
как и прежде.

Здесь же — кто в чате последний: исход, пришедший после того, как человек нажал или написал что-то ещё, не
кладёт подсветку и слой на экран, который тот уже открыл (`latest`).

Память — процесса: перезапуск обрывает и сами нажатия.
"""
from __future__ import annotations

import contextlib
import html
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, cast

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.client.session.middlewares.base import NextRequestMiddlewareType
from aiogram.methods import AnswerCallbackQuery, Response, TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from awgbot.bot.callbacks import HideCB
from awgbot.render import chat as chat_words
from awgbot.render.textfmt.atoms import fail as fail_line, toast as fit, toast_cap

log = logging.getLogger("awgbot.bot.tg")

OPEN, TAKEN, SENT = 0, 1, 2                 # ответа нет; взят, ещё не ушёл; ушёл
CHATS_CAP: Final = 4096                     # чатов в памяти «кто последний»: поток чатов не растит её без края

# окна, о которых сообщения после сторожа нет: устаревшая кнопка — экран и так уже другой
QUIET: Final = frozenset({chat_words.STALE, toast_cap(chat_words.STALE), chat_words.STALE_MENU})

@dataclass(slots=True)
class _Press:
    """Нажатие на учёте: состояние ответа, его чат (куда сказать отказ сообщением; None — без сообщения) и сказан
    ли отказ сообщением. Одна запись на нажатие: заводится и снимается целиком, состояний вроде «сказано» у
    нажатия не на учёте не бывает."""
    state: int = OPEN
    chat: int | None = None
    told: bool = False


_presses: Final[dict[str, _Press]] = {}
_last: Final[dict[int, str]] = {}           # чат → последнее нажатие или сообщение человека


@contextlib.contextmanager
def track(cb: CallbackQuery) -> Iterator[None]:
    """Нажатие на учёте, пока обрабатывается: ответ на него — один."""
    _presses[cb.id] = _Press(chat=cb.message.chat.id if cb.message is not None else None)
    try:
        yield
    finally:
        _presses.pop(cb.id, None)


def take(qid: str) -> bool:
    """Взять ответ на нажатие: `True` — отвечать мне, никто другой уже не ответит. Нажатие не на учёте — `True`."""
    got = _presses.get(qid)
    if got is None:
        return True
    if got.state != OPEN:
        return False
    got.state = TAKEN
    return True


def spent(qid: str) -> bool:
    """Ответ на нажатие уже взят или ушёл."""
    got = _presses.get(qid)
    return got is not None and got.state != OPEN


def _send(qid: str) -> bool:
    got = _presses.get(qid)
    if got is None:
        return True
    if got.state == SENT:
        return False
    got.state = SENT
    return True


async def outcome(cb: CallbackQuery, toast: str, *, alert: bool = False, fail: str = "") -> None:
    """Исход действия ответом на нажатие: удача — всплывашкой `toast` (`alert` — окном), отказ `fail` важнее неё и всегда
    окном; сказать нечего — пустой ответ, иначе спиннер на кнопке."""
    await cb.answer(toast_cap(fail) if fail else fit(toast) if toast else None, show_alert=alert or bool(fail))


async def late(bot: Bot, qid: str, text: str) -> None:
    """Отказ нажатию, ответ которого уже потрачен: сообщением «⚠️ …» со «Скрыть» в его чат, один раз на нажатие.
    Нажатие не на учёте или без чата — сказать негде."""
    got = _presses.get(qid)
    if got is None or got.chat is None or got.told:
        return
    got.told = True
    await say(bot, got.chat, text)


async def say(bot: Bot, chat: int, text: str) -> None:
    """Отказ сообщением «⚠️ …» со «Скрыть»: исход, которому нет места на экране. Не ушло — строка журнала."""
    hide = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=chat_words.HIDE,
                                                                       callback_data=HideCB().pack())]])
    try:
        await bot.send_message(chat_id=chat, text=fail_line(html.escape(text, quote=False)), reply_markup=hide)
    except Exception as e:                                 # noqa: BLE001 — сказать больше нечем
        log.info("отказ сообщением не ушёл: %s", type(e).__name__)


def _mark(event: CallbackQuery | Message) -> tuple[int, str] | None:
    if isinstance(event, CallbackQuery):
        return (event.message.chat.id, "q" + event.id) if event.message is not None else None
    return event.chat.id, f"m{event.message_id}"


def arrived(event: CallbackQuery | Message) -> None:
    """Человек нажал или написал: теперь последнее в его чате — это."""
    got = _mark(event)
    if got is None:
        return
    chat, mark = got
    _last.pop(chat, None)
    if len(_last) >= CHATS_CAP:
        _last.pop(next(iter(_last)))
    _last[chat] = mark


def latest(event: CallbackQuery | Message) -> bool:
    """После `event` человек в этом чате ничего не нажимал и не писал. Событие мимо входа — последнее."""
    got = _mark(event)
    if got is None:
        return True
    chat, mark = got
    return _last.get(chat, mark) == mark


class Guard:
    """Посредник сессии: второй ответ на нажатие на учёте не уходит — вызывающему ответ «принят», как ответил бы
    Telegram, иначе обработчик, ответивший после сторожа, упал бы на пустом месте. Неушедшее окно (отказ) —
    сообщением (`late`): здесь сходятся все пути отказа нажатию — вход, `errors`, окна обработчиков."""

    async def __call__(self, make_request: NextRequestMiddlewareType[TelegramType], bot: Bot,
                       method: TelegramMethod[TelegramType]) -> Response[TelegramType]:
        if isinstance(method, AnswerCallbackQuery) and not _send(method.callback_query_id):
            log.info("ответ на нажатие уже дан — второй не ушёл")
            if method.show_alert and method.text and method.text not in QUIET:
                await late(bot, method.callback_query_id, method.text)
            return cast("Response[TelegramType]", True)
        return await make_request(bot, method)


def guard(session: BaseSession) -> None:
    """Поставить посредника на сессию, если его там ещё нет. Сессия бота ставит его первым (`session.make`): тогда
    неушедший ответ не видит и учёт живости Telegram."""
    if not any(isinstance(m, Guard) for m in session.middleware):
        session.middleware(Guard())


__all__ = ["CHATS_CAP", "Guard", "QUIET", "arrived", "guard", "late", "latest", "outcome", "say", "spent", "take", "track"]
