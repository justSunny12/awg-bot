"""live.py — живые сообщения долгих действий и окна итогов обновления.

Строка очереди с ключом `live` (ход набора `fleet:<ход>`, подключение шлюза `join:<слот>:<номер>`, вопросы шлюза
`q:<раздел>`, `q:link`) — одно сообщение на ключ в чате: первая строка ключа шлёт его новым (звук — как решила
очередь), следующие правят его, строка с `live_end` правит и снимает запись. Запись — в базе бота
(`store.live`): новый процесс правит то же сообщение. Правка «без изменений» — успех; сообщения больше нет —
строка журнала, строка доставлена, запись остаётся до закрытия ключа (перерисовывать новым сообщением посреди
хода — второе живое сообщение того же хода). Telegram не разобрал разметку — та же правка запасной строкой.

Текст по виду ключа строит построитель раздела (`register`); его чтения идут **от имени человека этого чата**
(`telegram:<чат>`): содержимое показа читается от того, кому показ. Отказ `denied` — этому чату строка не
показывается. Построителя нет — сообщение, собранное из шаблона строки, как есть.

Гонка «строка раньше ответа действия»: действие, которое заводит ключ (начать ход, подключить шлюз), отвечает
номером уже после того, как событие начала выпущено. Обработчик перед действием говорит `expect` — сообщение
под нажатой кнопкой ждёт строку этого вида ключа в чате; строка без записи ложится в него, а не новым
сообщением. Ответ действия — `bind`, отказ — `cancel`. Ожидание живёт только в памяти процесса: после
перезапуска ждать некому — обработчик, который его поставил, тоже ушёл.

Окна итогов (`reports`): новое окно с «⬅️ В меню» снимает кнопку у всех прежних, запоздалое — у себя.
"""
from __future__ import annotations

import logging
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Final

from aiogram import Bot
from aiogram.exceptions import ClientDecodeError, TelegramAPIError

from awgbot.agent.notify.eventq.model import Event
from awgbot.bot.agent import Link, acting
from awgbot.bot.events import compose
from awgbot.bot.events.compose import Note
from awgbot.bot.events.reads import Denied
from awgbot.bot.store import Db
from awgbot.bot.store import live as records
from awgbot.bot.store import report as windows
from awgbot.bot.tg import send as tg
from awgbot.bot.tg.pace import Pace
from awgbot.bot.tg.send import Sent
from awgbot.proto.errors import RemoteError

log = logging.getLogger("awgbot.bot.live")

# построитель вида ключа: что показать в чате по строке (чтения — от имени человека чата)
Builder = Callable[[Link, int, Event, Note], Awaitable[Note]]

_builders: dict[str, Builder] = {}

# ключи, закрытые в этом процессе, помнятся, чтобы поздний `bind` обработчика не завёл запись закрытого хода
_ENDED_CAP: Final = 200


@dataclass
class _Mem:
    waits: dict[tuple[int, str], int] = field(default_factory=dict)          # (чат, вид) → ждущее сообщение
    bound: dict[tuple[str, int], int] = field(default_factory=dict)          # (ключ, чат) → сообщение
    ended: OrderedDict[tuple[str, int], None] = field(default_factory=OrderedDict)


# память процесса — при своей базе: у двух баз (тесты, два процесса) ожидания разные
_mem: weakref.WeakKeyDictionary[Db, _Mem] = weakref.WeakKeyDictionary()


def _of(db: Db) -> _Mem:
    mem = _mem.get(db)
    if mem is None:
        mem = _mem[db] = _Mem()
    return mem


def kind_of(key: str) -> str:
    """Вид ключа — его первое слово (`fleet`, `join`, `q`)."""
    return key.partition(":")[0]


def register(prefix: str, builder: Builder) -> None:
    """Построитель сообщения ключей вида `prefix`; повторная регистрация заменяет прежнего."""
    _builders[prefix] = builder


def expect(db: Db, chat: int, message: int, prefix: str) -> None:
    """Сообщение `message` ждёт первую строку ключа вида `prefix` в чате (до ответа действия)."""
    _of(db).waits[(chat, prefix)] = message


def cancel(db: Db, chat: int, prefix: str) -> None:
    """Действие отказало — ожидание снято."""
    _of(db).waits.pop((chat, prefix), None)


async def bind(db: Db, key: str, chat: int, message: int, *, at: str) -> None:
    """Ответ действия назвал ключ: его сообщение — `message`, ожидание вида снято. Ключ, уже закрытый строкой
    раньше ответа, записи не заводит."""
    mem = _of(db)
    mem.waits.pop((chat, kind_of(key)), None)
    if (key, chat) in mem.ended:
        return
    mem.bound[(key, chat)] = message
    await db.run(records.bind, key, chat, message, at)


def _ended(mem: _Mem, key: str, chat: int) -> None:
    mem.bound.pop((key, chat), None)
    mem.ended[(key, chat)] = None
    while len(mem.ended) > _ENDED_CAP:
        mem.ended.popitem(last=False)


async def _put(bot: Bot, chat: int, message: int | None, note: Note, silent: bool, pace: Pace) -> Sent:
    if message is None:
        return await tg.send(bot, chat, note.text, note.markup, silent=silent, pace=pace)
    return await tg.edit(bot, chat, message, note.text, note.markup, pace=pace)


async def deliver(link: Link, bot: Bot, db: Db, chat: int, event: Event, note: Note, *,
                  pace: Pace) -> Sent | Denied:
    """Строка с ключом `live` одному чату: новое сообщение или правка его сообщения по записи. `Denied` —
    построитель получил отказ `denied` от имени человека чата: чату строка не показывается. Звук первого
    сообщения — `note.silent` (признак очереди), построитель его не меняет."""
    key = event.live
    prefix = kind_of(key)
    build = _builders.get(prefix)
    shown = note
    if build is not None:
        try:
            with acting(f"telegram:{chat}"):
                shown = await build(link, chat, event, note)
        except RemoteError as e:
            if e.name != "denied":
                raise
            return Denied(f"live:{prefix}")
    mem = _of(db)
    held = mem.bound.get((key, chat))
    if held is None:
        held = await db.run(records.of, key, chat)
    stored = held is not None
    waited = False
    if held is None:
        held = mem.waits.pop((chat, prefix), None)
        waited = held is not None
    sent = await _put(bot, chat, held, shown, note.silent, pace)
    if sent.outcome == "markup":
        log.warning("live: %s — Telegram не разобрал разметку, запасная строка", prefix)
        sent = await _put(bot, chat, held, compose.fallback(event), note.silent, pace)
    if sent.outcome == "gone" and held is not None:
        log.info("live: сообщение %s в чате %d не правится — строка доставлена, запись остаётся", prefix, chat)
        sent = Sent("ok", message=held)
    if not sent.done:
        if waited and held is not None:
            mem.waits.setdefault((chat, prefix), held)
        return sent
    message = held if held is not None else sent.message
    if event.live_end:
        _ended(mem, key, chat)
        if stored:
            await db.run(records.unbind, key, chat)
    elif not stored and message is not None:
        mem.bound[(key, chat)] = message
        await db.run(records.bind, key, chat, message, str(event.at))
    return sent


_STRIP_FAILED: Final = (TelegramAPIError, ClientDecodeError, OSError)


async def _strip(bot: Bot, chat: int, message: int, pace: Pace) -> None:
    await pace.turn(chat)
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=message, reply_markup=None)
    except _STRIP_FAILED as e:
        # не снялась (сообщение удалено, сеть) — окно уже забыто: следующего шанса нет, как и прежде
        log.info("live: кнопка окна итогов в чате %d не снята: %s", chat, type(e).__name__)


async def reports(bot: Bot, db: Db, keep: windows.Window | None, *, at: str, pace: Pace) -> None:
    """Окно итогов `keep` (чат, сообщение) доставлено, `at` — момент его события: снять «⬅️ В меню» у всех
    прежних окон (тексты остаются) и запомнить это; окно старше уже показанного — снять кнопку у него самого.
    `keep=None` — объявлено новое окно без своей «В меню»: прежние гаснут."""
    for chat, message in await db.run(windows.turn, keep, at):
        await _strip(bot, chat, message, pace)


__all__ = ["Builder", "bind", "cancel", "deliver", "expect", "kind_of", "register", "reports"]
