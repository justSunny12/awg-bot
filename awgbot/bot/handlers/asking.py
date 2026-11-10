"""asking.py — многошаговый ввод: кнопка отмены только у последнего сообщения.

Приглашение к вводу и его переспросы идут одно за другим; «✖️ Отмена» (или
своя клавиатура шага) должна быть у последнего, с прежнего она снимается —
иначе после пары неудачных вводов кнопка уезжает вверх, а в чате висят
несколько одинаковых. Сообщение с кнопкой помнит состояние ввода (`ask_msg`):
его кладут `ask_here` и те, кто открывает ввод сам. Имена отдаёт и `common`."""
from __future__ import annotations

from awgbot.bot import keyboards as kb


async def ask_next(message, services, state, text: str, reply_markup):
    """Следующее приглашение или переспрос многошагового диалога: «✖️ Отмена» — только у
    последнего сообщения, с прежнего кнопка снимается (иначе после пары неудачных вводов
    кнопка уезжает вверх, а в чате висят несколько одинаковых)."""
    prev = (await state.get_data()).get("ask_msg")
    if prev and reply_markup is not None:             # новой кнопки нет — прежнюю не снимаем
        try:
            await message.bot.edit_message_reply_markup(chat_id=message.chat.id, message_id=int(prev),
                                                        reply_markup=None)
        except Exception:                             # noqa: BLE001 — сообщение удалено или кнопок уже нет
            pass
    from awgbot.bot.handlers.common import ask_tracked
    sent = await ask_tracked(message, services, text, reply_markup=reply_markup)
    await state.update_data(ask_msg=sent.message_id)
    return sent


async def reask(message, services, state, text: str, reply_markup=None):
    """Переспрос открытого ввода («не разобрал — попробуй ещё раз»): кнопка отмены переезжает
    на него с прежнего сообщения. Своей клавиатуры нет — «✖️ Отмена» экрана-контекста из
    данных ввода (ask_here); контекста нет (ввод открыт не через ask_here) — без кнопки, как прежде."""
    if reply_markup is None:
        data = await state.get_data()
        if data.get("ctx_kind"):
            reply_markup = kb.cancel_input(str(data["ctx_kind"]), int(data.get("ctx_ref") or 0))
    return await ask_next(message, services, state, text, reply_markup)
