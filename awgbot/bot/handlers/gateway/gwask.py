"""gwask.py — вопросы с сервера AWG в чате бота шлюза над клиентом агента: «⏳ Ответить (N)» на
панели, «Применить» / «⬅️ Отмена» приглашения, «✅ Принять» / «⬅️ Оставить своё» вопроса.

Одно живое меню — один вопрос: ответил — следующий в очереди новым сообщением, очередь пуста —
панель. Вопросы читает `gw.questions` (по дороге агент снимает потерявшие смысл); каким
сообщением показан вопрос, помнит хранилище бота (`question_msg_put`: итог и отзыв ключей линка
поправят его, снятый сервером вопрос о копии настроек свернётся под кат — правит клиент канала по
этой отметке); ответ — `gw.answer` на отпечаток серверного значения
из того же чтения (ответ серверу уходит из тела операции — сразу или первым словом новой сессии).
Аплинк, почта и аккаунты администратора, поправленные руками, пока вопрос висел, снимаются без
памятки (`gw.question_drop_stale`) — до ответа, как прежде.

Вопрос, который открывает событие очереди без нажатия (интерфейс событий процесса), — прежняя
сборка (ask.py).
"""
from __future__ import annotations

import logging
from typing import Any

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.gw.model import Question
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import GwCB
from awgbot.bot.errors import error_text
from awgbot.bot.handlers.common import call, edit_nav, send_menu_to
from awgbot.bot.screens import gwbot
from awgbot.proto.errors import ApiError

from ._router import router
from .home import show_panel

log = logging.getLogger("awgbot.gateway")

_SECTIONS = ("link", "uplink", "admin", "mail", "keep", "keep_dev", "keep_same")


def _find(queue: list[Question], section: str) -> Question | None:
    """Вопрос раздела в очереди; копия настроек — любой из трёх её видов (ответ один на вопрос)."""
    want = gwbot.KEEP if section in gwbot.KEEP else (section,)
    return next((q for q in queue if q.section in want), None)


async def _shown(store: Any, q: Question, chat_id: int, message_id: int) -> None:
    """Вопрос показан этим сообщением: приглашение о ключах — с отпечатком (итог правит только своё
    приглашение), копия настроек — с текстом (снятый вопрос сворачивается под кат с ним)."""
    if q.section in gwbot.MARKED and message_id:
        section = "link" if q.section == "link" else "keep"
        await call(store.question_msg_put, section, chat_id, message_id,
                   texts.cfg_question_text(gwbot.question_shape(q)), q.server_print if section == "link" else "")


async def show_first(bot: Any, agent: Any, store: Any, chat_id: int) -> bool:
    """Открыть первый вопрос очереди живым меню (новым сообщением); очередь пуста — False."""
    queue = await gwbot.questions(agent)
    if not queue:
        return False
    q = queue[0]
    msg_id = await send_menu_to(bot, store, chat_id, *gwbot.question_parts(q))
    await _shown(store, q, chat_id, msg_id)
    return True


@router.callback_query(GwCB.filter(F.action == "cfg_ask"))
async def gw_cfg_ask(cb: CallbackQuery, state: FSMContext, agent, store):
    """«⏳ Ответить (N)» на панели: первый вопрос очереди — правкой панели."""
    await state.clear()
    queue = await gwbot.questions(agent)
    if not queue:
        await cb.answer(ui.toast(texts.QUESTIONS_NONE))
        await show_panel(cb.message, agent, store, cb)
        return
    q = queue[0]
    await edit_nav(cb, store, *gwbot.question_parts(q))
    await _shown(store, q, cb.message.chat.id, cb.message.message_id)
    await cb.answer()


@router.callback_query(GwCB.filter(F.action.in_({"cfg_no", "cfg_ok!"})))
async def gw_cfg_answer(cb: CallbackQuery, callback_data: GwCB, state: FSMContext, agent, store):
    """Ответ: у приглашения — «⬅️ Отмена» / «Применить», у вопроса — «⬅️ Оставить своё» (памятка
    по отпечатку серверного значения) / «✅ Принять». Итог — правкой сообщения; следующее в
    очереди — новым меню."""
    section = callback_data.val if callback_data.val in _SECTIONS else ""
    accept = callback_data.action == "cfg_ok!"
    if not section:
        await cb.answer(ui.toast("Кнопка устарела — открой раздел заново"))
        return
    if section == "link":
        await _rekey_answer(cb, agent, store, accept)
        return
    if section in gwbot.KEEP:
        await _keep_answer(cb, agent, store, accept)
        return
    if await agent.gw.question_drop_stale(section):
        await edit_nav(cb, store, texts.QUESTION_STALE[section], None)
        await cb.answer()
        await _next_or_panel(cb, agent, store)
        return
    if section == "uplink" and accept:
        await _uplink_accept(cb, agent, store)
        return
    if section == "mail" and accept:
        await _mail_accept(cb, agent, store)
        return
    q = _find(await gwbot.questions(agent), section)
    answer = None if q is None else await agent.gw.answer(section, q.server_print, accept)
    if answer is None or answer.state == "stale":
        await cb.answer(ui.toast("Вопрос уже решён"))
        await show_panel(cb.message, agent, store, cb)
        return
    await edit_nav(cb, store, texts.cfg_answer_text(section, accept, _note(answer)), None)
    await cb.answer()
    await _next_or_panel(cb, agent, store)


def _note(answer: Any) -> dict[str, Any]:
    """Исход ответа — в форме, которую читает итог: принято, а проверка или применение не прошли
    (почта сохранена, вход не вышел; аккаунты не заменены; аплинк не встал — как кончилось)."""
    if not answer.accepted:
        return {}
    if answer.state == "failed" or answer.why:
        note = {"state": "fail", "why": answer.why}
        if answer.how:
            note.update(how=answer.how, back_why=answer.back_why)
        return note
    return {"state": "ok"}


async def _rekey_answer(cb: CallbackQuery, agent: Any, store: Any, accept: bool) -> None:
    """Ключи линка: «Применить» — согласие серверу (переключение поведёт он, итог придёт отдельным
    сообщением), «Отмена» — переход снят."""
    q = _find(await gwbot.questions(agent), "link")
    answer = None if q is None else await agent.gw.answer("link", q.server_print, accept)
    if answer is None or answer.state == "stale":
        await cb.answer(ui.toast("Вопрос уже решён"))
        await show_panel(cb.message, agent, store, cb)
        return
    if not accept:
        # отказ — переходу конец: поздний отзыв сервером это сообщение уже не правит
        await call(store.question_msg_drop, "link")
    await edit_nav(cb, store, texts.cfg_answer_text("link", accept, None), None)
    await cb.answer()
    await _next_or_panel(cb, agent, store)


async def _keep_answer(cb: CallbackQuery, agent: Any, store: Any, accept: bool) -> None:
    """Настройки шлюза из бэкапа сервера (или прежнего устройства): «вернуть / перенести» —
    применить, «оставить» — своё; в обоих случаях сервер AWG сохранит то, что стоит после ответа.
    Не применилось — вопрос остаётся: панель с «⏳ Ответить», а не тот же вопрос снова."""
    q = _find(await gwbot.questions(agent), "keep")
    try:
        answer = None if q is None else await agent.gw.answer(q.section, q.server_print, accept)
    except ApiError as e:                                 # честный отказ: вопрос остаётся
        log.warning("gateway: ответ о настройках из бэкапа не принят: %s", e)
        await cb.answer(ui.toast(texts.keep_answer_failed(error_text(e))), show_alert=True)
        return
    if q is None or answer is None or answer.state == "stale":
        await cb.answer(ui.toast(texts.QUESTION_ANSWERED))
        await show_panel(cb.message, agent, store, cb)
        return
    error = answer.why if answer.state == "failed" else ""
    if not error:
        await call(store.question_msg_drop, "keep")       # ответ правит это сообщение сам
    await edit_nav(cb, store, texts.keep_answer_text({"accepted": accept, "why": q.keep_why, "from": q.keep_from,
                                                      "at": q.keep_at or "", "error": error}), None)
    await cb.answer()
    if error:
        await show_panel(cb.message, agent, store, keep_id=cb.message.message_id)
        return
    await _next_or_panel(cb, agent, store)


async def _mail_accept(cb: CallbackQuery, agent: Any, store: Any) -> None:
    """Почта с сервера: применение — вход по IMAP и SMTP, до 20 с. Ответ на нажатие сразу (иначе
    Telegram крутит загрузку, и человек жмёт снова), кнопки вопроса прочь на время проверки (второе
    нажатие не начнёт вторую), итог — правкой того же сообщения."""
    q = _find(await gwbot.questions(agent), "mail")
    if q is None:
        await cb.answer(ui.toast(texts.QUESTION_ANSWERED))
        await show_panel(cb.message, agent, store, cb)
        return
    await cb.answer(ui.toast(texts.MAIL_CHECKING_TOAST))
    await _show(cb, store, texts.MAIL_CHECKING, new_on_fail=False)
    answer = await agent.gw.answer("mail", q.server_print, True)
    if answer.state == "stale":
        await _show(cb, store, texts.QUESTION_ANSWERED)
        await _next_or_panel(cb, agent, store)
        return
    await _show(cb, store, texts.cfg_answer_text("mail", True, _note(answer)))
    await _next_or_panel(cb, agent, store)


async def _uplink_accept(cb: CallbackQuery, agent: Any, store: Any) -> None:
    """Аплинк — дорога бота в Telegram: сначала сказать, что сейчас пропадём, потом применять (до
    минуты пробы); итог — правкой, а не вышло (сессия Telegram умерла вместе с прежним аплинком) —
    новым сообщением."""
    q = _find(await gwbot.questions(agent), "uplink")
    if q is None:
        # как у ключей линка: всплывашка и панель, без правки сообщения тем же текстом
        await cb.answer(ui.toast(texts.QUESTION_ANSWERED))
        await show_panel(cb.message, agent, store, cb)
        return
    await cb.answer()
    await _show(cb, store, texts.UPLINK_APPLYING, new_on_fail=False)
    answer = await agent.gw.answer("uplink", q.server_print, True)
    if answer.state == "stale":
        await _show(cb, store, texts.QUESTION_ANSWERED)
        await _next_or_panel(cb, agent, store)
        return
    if answer.state == "busy":
        # обвязку применяет прогон юнита — ничего не тронуто, вопрос на месте
        again = _find(await gwbot.questions(agent), "uplink")
        if again is not None:
            text, _markup = gwbot.question_parts(again)
            await _show(cb, store, text + "\n" + texts.UPLINK_BUSY, kb.gateway_cfg_question_kb("uplink"))
        return
    await _show(cb, store, texts.cfg_answer_text("uplink", True, _note(answer)))
    await _next_or_panel(cb, agent, store)


async def _show(cb: CallbackQuery, store: Any, text: str, markup: Any = None, new_on_fail: bool = True) -> None:
    """Правка сообщения; не вышло — новым сообщением (после смены аплинка прежние соединения с
    Telegram мертвы, правка может упасть по таймауту)."""
    try:
        await edit_nav(cb, store, text, markup)
        return
    except Exception as e:                                # noqa: BLE001
        log.warning("gateway: сообщение не исправлено: %s", e)
    if not new_on_fail:
        return
    try:
        await send_menu_to(cb.message.bot, store, cb.message.chat.id, text, markup)
    except Exception as e:                                # noqa: BLE001
        log.warning("gateway: итог не показан и новым сообщением: %s", e)


async def _next_or_panel(cb: CallbackQuery, agent: Any, store: Any) -> None:
    try:
        if not await show_first(cb.message.bot, agent, store, cb.message.chat.id):
            await show_panel(cb.message, agent, store, keep_id=cb.message.message_id)
    except Exception as e:                                # noqa: BLE001
        log.warning("gateway: следующее в очереди не показано: %s", e)


__all__ = ["gw_cfg_answer", "gw_cfg_ask", "show_first"]
