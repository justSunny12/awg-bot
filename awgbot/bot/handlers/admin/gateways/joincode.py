"""joincode.py — код с экрана шлюза: администратор присылает его сообщением, нажимать ничего не нужно.

Шага диалога у кода нет: приглашение стоит на сообщении подключения с той минуты, как шлюз подключился, и держится на
самой заявке — перезапуск бота между подключением и кодом его не теряет, а ввод, открытый в меню (имя устройства, порт),
остаётся жив. Поэтому текст узнаётся по форме. Диалога нет — короткое слово; открыт другой ввод — только код, как он стоит
на экране шлюза, `XXX-XXX`: всё прочее прислано туда. Нет заявки, которая ждёт код и показана в этом чате, — текст идёт
дальше по маршрутам, будто этого разбора нет. Агента спрашивают после формы и записи чата: они ничего не стоят.

Заявок несколько — код той, на чьё сообщение ответили, иначе подключившейся последней. Присланный код уходит из чата
сразу; ни в журнал, ни в данные диалога он не попадает. Второе сообщение, пришедшее, пока первое ждёт агента, попытки не
тратит. Отправить код и назвать исход — `bot/gateways/joincode.py`.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from awgbot.agent.slots.model import Join
from awgbot.bot import reads, tidy
from awgbot.bot.agent import Link
from awgbot.bot.filters import RoleFilter
from awgbot.bot.gateways import joincode, joining
from awgbot.bot.middleware import ADMIN
from awgbot.bot.store import Db
from awgbot.bot.store import live as records
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock

CODE_MAX: Final = 16                       # длиннее код не бывает: договор такой не примет
_SHOWN: Final = re.compile(r"[0-9A-Za-z]{3}-[0-9A-Za-z]{3}")          # код, как он стоит на экране шлюза
_SPACED: Final = re.compile(r"[0-9A-Za-z]{6}")                        # код, набранный с пробелами: прочие фразы — не код
_NOT_CODE: Final = frozenset("/:@")                                   # команда, ссылка, адрес
_LINKS: Final = frozenset({"url", "text_link", "email"})

# заявка → сколько раз её код брали и отпускали; нечётное — код сейчас у агента. Счёт, а не отметка: сообщение, пришедшее
# при занятой заявке, могло дочитать её уже после ответа первому — и потратило бы вторую попытку
_turns: dict[str, int] = {}


def _claim(jid: str, seen: Mapping[str, int]) -> bool:
    """Взять заявку; занята или её брали с тех пор, как пришло сообщение (`seen`), — `False`."""
    n = _turns.get(jid, 0)
    if n % 2 or n != seen.get(jid, 0):
        return False
    _turns[jid] = n + 1
    return True


def _shaped(message: Message, free: bool) -> str | None:
    """Код из текста без пробелов и дефисов; не похож — `None`. `free` — другого ввода нет."""
    text = (message.text or "").strip()
    if _SHOWN.fullmatch(text):
        return text.replace("-", "")
    if not free or _NOT_CODE & set(text) or any(e.type in _LINKS for e in message.entities or ()):
        return None
    parts = text.split()
    code = "".join(parts).replace("-", "")
    if not 0 < len(code) <= CODE_MAX or (len(parts) > 1 and not _SPACED.fullmatch(code)):
        return None
    return code


async def _asking(message: Message, db: Db) -> list[tuple[int, str, int]]:
    """Заявки, чьи сообщения подключения есть в чате, — (слот, заявка, сообщение), подключившаяся последней первой; ответ на
    одно из них — только она."""
    rows = [(*joining.parsed(key), mid) for key, chat, mid in reversed(await db.run(records.held, joining.PREFIX))
            if chat == message.chat.id]
    to = message.reply_to_message
    return [r for r in rows if to is not None and r[2] == to.message_id] or rows


async def _target(link: Link, rows: list[tuple[int, str, int]]) -> tuple[Join, int] | None:
    """Первая из заявок, которая ждёт код, и её сообщение."""
    got = reads.batch_ok(await reads.batched(link, [joining.slots(link).join.call(slot) for slot, _, _ in rows]), "")
    for join, (_, jid, mid) in zip(got, rows, strict=True):
        if join is not None and join.id == jid and join.state == "connected":
            return join, mid
    return None


async def on_text(message: Message, state: FSMContext, db: Db, link: Link, clock: Clock, **data: Any) -> None:
    seen = dict(_turns)
    code = _shaped(message, await state.get_state() is None)
    rows = await _asking(message, db) if code is not None else []
    if code is None or not rows:
        raise SkipHandler()
    try:
        found = await _target(link, rows)
    except RemoteError:                                    # заявка не прочитана: о коде агент не слышал, приглашение стоит
        await tidy.forget_secret(message)
        raise
    if found is None:
        raise SkipHandler()
    join, mid = found
    mine = _claim(join.id, seen)
    try:
        await tidy.forget_secret(message)
        if mine:
            await joining.put(message.bot, message.chat.id, mid, await joincode.send(link, db, clock, data, join, code))
    finally:
        if mine:
            _turns[join.id] += 1


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер: один и тот же в два не включить. Стоит раньше разделов — ввод, открытый в
    меню, забрал бы код себе."""
    router = Router(name="join_code")
    router.message.filter(RoleFilter(ADMIN))
    router.message(F.text)(on_text)
    return router


__all__ = ["CODE_MAX", "make_router", "on_text"]
