"""backup_phrase.py — ключевая фраза копий: ввод в два шага слоем над «💾 Бэкапы», дважды, чтобы исключить опечатку.

Сообщение с фразой удаляется первым шагом обработчика — до проверки диалога и до разбора: в истории чата фраза не
остаётся, даже когда она негодна или пришла вне шага. Первая фраза не хранится ни в данных диалога, ни в журнале: там
лишь соль и отпечаток, второй ввод сверяется с ним; агенту уходит вторая. Пробелы по краям не в счёт — как у агента.

Не совпали — «начнём заново»: снова первый шаг. Не текст — переспрос того же шага. Короче предела и отказ записи
по той же причине — переспрос первого шага; иной отказ говорит вход, а второй шаг остаётся живым. Шаг берёт диалог до
записи: второе сообщение, пришедшее вместе с первым, фразу второй раз не пишет.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import PHRASE_MIN, SHORT
from awgbot.bot import dialog, errors, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import phrase as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.settings import section
from awgbot.bot.states import BackupPassphrase
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import STR_MAX
from awgbot.render.clock import Clock
from awgbot.render.settings import phrase as words

KIND: Final = sections.kind(sections.BACKUPS)
FIRST: Final = "backup_phrase:first"     # вид диалога шага: метка меняется с шагом, ввод прежнего шага гаснет
SECOND: Final = "backup_phrase:second"
SALT: Final = "phrase_salt"
PRINT: Final = "phrase_print"
# отпечаток первой фразы — медленный (scrypt): данные диалога лежат в хранилище бота, и короткую фразу по быстрому
# отпечатку подобрали бы перебором
_COST: Final = {"n": 1 << 14, "r": 8, "p": 1, "dklen": 32}


def _print(phrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(phrase.encode(), salt=salt, **_COST)


def _typed(message: Message) -> str:
    """Фраза сообщения без пробелов по краям; не текст — переспрос."""
    if message.text is None:
        raise section.Bad(words.TEXT_ONLY)
    return message.text.strip()


def _checked(phrase: str) -> str:
    if len(phrase) < PHRASE_MIN:
        raise section.Bad(words.short(PHRASE_MIN))
    if len(phrase.encode()) > STR_MAX:
        raise section.Bad(words.LONG)
    return phrase


async def _first(state: FSMContext) -> None:
    await state.set_state(BackupPassphrase.first)
    await dialog.opened(state, FIRST)


async def on_phrase(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                    clock: Clock | None = None, **data: Any) -> None:
    """«🔑 Задать ключевую фразу» и «сменить»: первый шаг слоем над разделом."""
    s = section.of(sections.BACKUPS)
    host = section.draw(s, await s.seen(link), gateways, clock, show.origin(cb)[1])
    await state.clear()
    await _first(state)
    await show.ask_over(cb, db, state, words.ask(PHRASE_MIN), KIND, 0, data, host)
    await cb.answer()


async def on_first(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    await tidy.forget_secret(message)                     # первым: фраза не ждёт в чате ни проверки, ни отказа
    memo = await dialog.alive(state, FIRST)
    ctx = dict(ctx, link=link)
    try:
        phrase = _checked(_typed(message))
    except section.Bad as bad:
        await show.back_to_context(message, db, memo, fail=str(bad), again=words.ask(PHRASE_MIN), state=state, **ctx)
        return
    salt = secrets.token_bytes(16)
    digest = await asyncio.to_thread(_print, phrase, salt)
    await dialog.claim(state, FIRST)
    await state.update_data({SALT: salt.hex(), PRINT: digest.hex()})
    await state.set_state(BackupPassphrase.second)
    await dialog.opened(state, SECOND)
    await show.ask_typed(message, db, KIND, 0, words.AGAIN, ctx, state=state)


async def _anew(message: Message, db: Db, state: FSMContext, memo: dict[str, Any], why: str, ctx: dict[str, Any]) -> None:
    """Снова первый шаг: отпечаток прежней фразы забыт."""
    await state.update_data({SALT: "", PRINT: ""})
    await _first(state)
    await show.back_to_context(message, db, memo, fail=why, again=words.ask(PHRASE_MIN), state=state, **ctx)


async def on_second(message: Message, state: FSMContext, db: Db, link: Link, **ctx: Any) -> None:
    await tidy.forget_secret(message)
    memo = await dialog.alive(state, SECOND)
    ctx = dict(ctx, link=link)
    try:
        phrase = _typed(message)
    except section.Bad as bad:
        await show.back_to_context(message, db, memo, fail=str(bad), again=words.AGAIN, state=state, **ctx)
        return
    digest = await asyncio.to_thread(_print, phrase, bytes.fromhex(str(memo[SALT])))
    if not hmac.compare_digest(digest, bytes.fromhex(str(memo[PRINT]))):
        await _anew(message, db, state, memo, words.MISMATCH, ctx)
        return
    try:
        async with dialog.acting(state, SECOND):
            await link.of(backups_api.Api, "backups").phrase_set(phrase)
    except RemoteError as e:
        if errors.why(e) != SHORT:
            raise
        await _anew(message, db, state, memo, words.short(PHRASE_MIN), ctx)
        return
    await state.clear()
    await show.back_to_context(message, db, memo, mark=words.PHRASE, state=state, **ctx)


def make_router() -> Router:
    router = Router(name="admin.settings.backup_phrase")
    router.callback_query(SetCB.filter((F.sec == sections.BACKUPS) & (F.act == "do") & (F.key == kb.KEY)))(on_phrase)
    router.message(BackupPassphrase.first)(on_first)
    router.message(BackupPassphrase.second)(on_second)
    return router


__all__ = ["make_router"]
