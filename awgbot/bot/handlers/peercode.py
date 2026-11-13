"""peercode.py — ввод аварийного кода в роли админа второго сервера (окно
кода, Т-РН2, Т-РН3): кнопка «🔑 Ввести аварийный код» → приглашение → код текстом.
Код принимается только от этого аккаунта (RoleFilter) и только пока приём
открыт; сообщение с кодом удаляется до ответа; код уходит транзитом в
процесс открытия — бот его не хранит. Роутер стоит перед peeradmin, иначе
текст с кодом ловил бы общий ответ роли.

Кнопка, приглашение, «⬅️ Отмена» и команда вместо кода — над клиентом агента
(peercodeask, регистрация — импортом ниже: команда раньше кода текстом). Сам
код — здесь, прежним слоем: после проверки процесс открытия запускает
исполнитель действий резерва."""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from awgbot.bot.handlers.common import call
from awgbot.bot.handlers.peercodeask import code_cancel, code_command, code_start  # noqa: F401 — регистрация раньше кода
from awgbot.bot.handlers.peerroutes import code as router
from awgbot.bot.states import PeerCode
from awgbot.bot.texts.reserve import peeradmin as pt


@router.message(PeerCode.value, F.text)
async def code_text(message: Message, state: FSMContext, services, **_):
    """Код из чата роли: удалить сообщение, проверить, итог (Т-РН3)."""
    from awgbot.runtime import rsvactions
    try:
        await message.delete()                            # код в чате не держим
    except Exception:                                     # noqa: BLE001
        pass
    data = await state.get_data()
    await state.clear()
    res = await call(services.reserve_code_in, int(message.from_user.id), message.text or "")
    if res.get("actions"):
        await rsvactions.run(res["actions"])
    peer = await call(services.reserve_peer_name)
    again = res.get("why") in ("wrong", "garbled") and (res.get("why") == "garbled" or int(res.get("left") or 0))
    prompt = data.get("prompt") or []
    if len(prompt) == 2 and not again:
        # приглашение к вводу — на месте экрана роли; после итога вернуть экран
        text, markup = await _role_screen(services)
        try:
            await message.bot.edit_message_text(text, chat_id=int(prompt[0]), message_id=int(prompt[1]), reply_markup=markup)
        except Exception:                                 # noqa: BLE001 — удалено, не изменилось
            pass
    await message.answer(pt.code_result(res, peer))
    if again:
        await state.set_state(PeerCode.value)
        await state.update_data(prompt=prompt)


async def _role_screen(services):
    from awgbot.bot.handlers.peeradmin import _screen
    return await _screen(services)
