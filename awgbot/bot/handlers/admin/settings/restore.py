"""restore.py — восстановление из присланной копии: файл в чат вне диалога ввода → осмотр агентом → вопрос с планом слоем
над «💾 Бэкапы» → «♻️ Восстановить» или «Отмена».

Приём. Файл, пришедший в открытый диалог ввода, — его обычный негодный ввод: сюда он не попадает. Имя не копии и не похоже
на неё — «не похоже на копию», файл остаётся в чате; больше предела по данным Telegram — не скачивается вовсе. Скачанное
лежит безымянным временным файлом (0600, на диске без имени) только на время осмотра и уходит при любом исходе. Осмотр
удался — живое меню новым сообщением: «Бэкапы» с вопросом (прежнее меню уходит, а с ним и вопрос о прежнем файле); раздел не
прочитался — один вопрос. Файл-сообщение остаётся в чате: он зашифрован. Отказ осмотра «не зашифрован» значит, что в чате
лежит открытый архив с ключами, — сообщение с ним убирается; прочие отказы говорят о файле, который расшифровать без фразы
нельзя, — он остаётся.

«♻️ Восстановить» берёт диалог вопроса до первого вызова: второе касание видит его взятым. Готовность спрашивается до ответа
на нажатие: уже восстанавливаю, файла нет, хост занят (вопрос остаётся, повтор тем же нажатием). Затем меню правится в «Восстанавливаю…» без кнопок — и только потом запуск: процесс агента остановят, ответ может не прийти, и это удача,
а не отказ. Отказ запуска — раздел с причиной словами.

«Отмена» отбрасывает файл и закрывает вопрос; отказ отбросить не мешает закрыть.
"""
from __future__ import annotations

import logging
import tempfile
from typing import Any, BinaryIO, Final

import aiohttp
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Document, Message

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import COPY_IN_MAX, OPEN, TOO_BIG
from awgbot.bot import dialog, errors, outcome, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import restore as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.place import Place
from awgbot.bot.settings import section
from awgbot.bot.store import Db
from awgbot.bot.tg import answers
from awgbot.common import timeouts
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Fd, Fingerprint
from awgbot.render import restore as plan_words
from awgbot.render.clock import Clock
from awgbot.render.settings import restore as words
from awgbot.render.textfmt.atoms import fail, toast_cap

log = logging.getLogger(__name__)
HOST: Final = sections.kind(sections.BACKUPS)          # хозяин вопроса и экран после него
ASK: Final = "restore_ask"               # вид диалога вопроса
FP: Final = "restore_fp"                 # отпечаток отложенной копии, о которой спросили
# имя файла копии — как его даёт снятие копии; переименованный, но с тем же началом — тоже копия: осмотр скажет
SUFFIX: Final = ".tgz.enc"
PREFIX: Final = "awg-bot-backup-"
# скачивание наружу: соединение держит коннектор сессии (`tg/session.py`), весь запрос — не дольше предела наружу
FETCH_S: Final = int(timeouts.OUT_TOTAL)
# у хоста занята установка или задание: копия цела, вопрос остаётся
HOST_BUSY: Final = frozenset({"update", "job"})
NAME_MAX: Final = 255                    # `backups.model.FileName`


def _copy_like(name: str) -> bool:
    return name.endswith(SUFFIX) or name.startswith(PREFIX)


def _named(name: str) -> str:
    """Имя для осмотра — в пределе договора: оно только называет файл, решений по нему агент не принимает."""
    return name[:NAME_MAX]


async def _fetch(bot: Bot, doc: Document, into: BinaryIO) -> bool:
    """Файл из Telegram в `into`; сеть, срок или отказ Bot API — `False`: осмотра не будет."""
    try:
        await bot.download(doc, destination=into, timeout=FETCH_S)
    except (TelegramAPIError, aiohttp.ClientError, TimeoutError, OSError) as e:
        log.warning("файл копии не скачался: %s", type(e).__name__)
        return False
    return True


async def _refused(message: Message, why: str) -> None:
    """Отказ на файл — сообщением со «Скрыть»: меню не трогается, файл в чате — как решил вызывающий."""
    assert message.bot is not None
    await answers.say(message.bot, message.chat.id, words.not_taken(why))


async def on_file(message: Message, state: FSMContext, db: Db, link: Link, gateways: bool = False,
                  clock: Clock | None = None, **data: Any) -> None:
    doc, bot = message.document, message.bot
    assert doc is not None and bot is not None and clock is not None    # фильтр маршрута — файл; часы показа кладёт вход
    name = doc.file_name or ""
    if not _copy_like(name):
        await _refused(message, plan_words.INSPECT_WHY["not_backup"])
        return
    if doc.file_size is not None and doc.file_size > COPY_IN_MAX:
        await _refused(message, plan_words.inspect_why(TOO_BIG))
        return
    with tempfile.TemporaryFile() as held:
        if not await _fetch(bot, doc, held):
            await _refused(message, words.NOT_FETCHED)
            return
        try:
            got = await link.of(backups_api.Api, "backups").inspect(Fd(held.fileno()), _named(name))
        except RemoteError as e:
            code = errors.why(e)
            said = plan_words.inspect_why(code, e.data) if code else ""
            if not said:
                raise
            if code == OPEN:
                await tidy.forget_secret(message)           # открытый архив с ключами в истории чата не остаётся
            await _refused(message, said)
            return
    s = section.of(sections.BACKUPS)
    try:
        host = section.draw(s, await s.seen(link), gateways, clock, Place.of(message))
    except RemoteError as e:                                # вопрос важнее раздела под ним
        errors.note(e, errors.kind_of(e))
        host = None
    await state.clear()
    await dialog.opened(state, ASK)
    await state.update_data({FP: str(got.fp)})
    layer = words.ask(got.plan, words.when(str(got.created_at), clock), kb.gateway, kb.answers(str(got.fp)))
    await show.over_new(message, db, layer, host)


def _launch_refused(e: RemoteError) -> str:
    """Отказ запуска словами; кода без слов нет — тогда слова входа."""
    why = str(e.data.get("why") or "")
    if e.name == "busy" and why in HOST_BUSY:
        return words.NOT_STARTED
    if e.name in ("busy", "failed") and why:
        said = plan_words.inspect_why(why, e.data)
        if said:
            return said
    return errors.said(errors.kind_of(e))


async def on_restore(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link,
                     **data: Any) -> None:
    memo = await dialog.claim(state, ASK)
    fp = str(memo.get(FP) or "")
    if not callback_data.val or not fp.startswith(callback_data.val):
        await dialog.reopen(state, memo, ASK)
        await cb.answer(words.OLD_BUTTON, show_alert=True)
        return
    backups = link.of(backups_api.Api, "backups")
    try:
        ready = await backups.restore_ready(Fingerprint(fp))
    except BaseException:
        await dialog.reopen(state, memo, ASK)
        raise
    if ready.running or (ready.file and ready.busy):
        await dialog.reopen(state, memo, ASK)
        await cb.answer(words.RUNNING if ready.running else toast_cap(fail(words.NOT_STARTED)), show_alert=True)
        return
    await state.clear()
    if not ready.file:
        await outcome.done_here(cb, db, (HOST, 0), data, toast=words.GONE, alert=True, state=state, link=link)
        return
    await show.edit(cb, db, words.LAUNCHING, None)
    try:
        await backups.restore(Fingerprint(fp))
    except RemoteError as e:
        if errors.unsure(e) is None:
            await outcome.done_here(cb, db, (HOST, 0), data, fail=_launch_refused(e), state=state, link=link)
            return
        errors.note(e, errors.kind_of(e))                   # процесс агента останавливают — ответа может и не быть
    await cb.answer()


async def on_drop(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    memo = await dialog.claim(state, ASK)                   # пока идёт запуск, отмена его копию не трогает
    fp = str(memo.get(FP) or "")
    if not callback_data.val or not fp.startswith(callback_data.val):
        await dialog.reopen(state, memo, ASK)               # вопрос о прежнем файле не отбрасывает нынешний
        await cb.answer(words.OLD_BUTTON, show_alert=True)
        return
    await state.clear()
    try:
        await link.of(backups_api.Api, "backups").restore_drop(Fingerprint(fp))
    except RemoteError as e:                                # закрыть вопрос это не мешает: через час агент уберёт файл сам
        errors.note(e, errors.kind_of(e))
    await outcome.done_here(cb, db, (HOST, 0), data, state=state, link=link)


def make_router() -> Router:
    router = Router(name="admin.settings.restore")
    router.message(StateFilter(None), F.document)(on_file)
    mine = (F.sec == sections.BACKUPS) & (F.act == "do")
    router.callback_query(SetCB.filter(mine & (F.key == kb.RESTORE)))(on_restore)
    router.callback_query(SetCB.filter(mine & (F.key == kb.DROP)))(on_drop)
    return router


__all__ = ["make_router"]
