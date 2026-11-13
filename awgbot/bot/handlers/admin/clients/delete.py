"""delete.py — часть пакета clients (см. __init__): удаление профиля над клиентом агента (новое
приглашение и вопрос об удалении — views.py).

Удаляет одна операция агента (`users.remove`) от `telegram:<номер>` под ключом нажатия: она же говорит
держателям снятых устройств — и при частичном отказе (снятые сняты в любом случае). Пир не снялся —
профиль остаётся: доступ работал бы, а записи, по которой его найти, не стало бы; имена неснятых — чтением
после отказа. Профиль администратора бот не удаляет заранее, агент отказывает тем же."""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import ClientCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import edit, send_menu
from awgbot.bot.screens import profcard as pc
from awgbot.bot.screens import profiles as pf
from awgbot.bot.texts.refusals.users import ADMIN_UNDELETABLE
from awgbot.proto.errors import ApiError
from .card import router


async def _names(agent, kept: list[int]) -> list[str]:
    """Имена неснятых устройств по порядку; устройства, которого уже нет, — без имени."""
    if not kept:
        return []
    got = await agent.batch(*(agent.devices.get.call(d) for d in kept), partial=True)
    return [d.name for d in got if not isinstance(d, ApiError)]


@router.callback_query(ClientCB.filter(F.action == "delete_yes"))
async def client_delete_apply(cb: CallbackQuery, callback_data: ClientCB, agent, store):
    target = await pf.profile(agent, callback_data.client_id)
    if target is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    if target.admin:
        await cb.answer(ADMIN_UNDELETABLE, show_alert=True)
        return
    try:
        res = await agent.users.remove(target.id)
    except ApiError as e:
        if not (e.name == "failed" and e.data.get("why") == NO_PROFILE):
            if not spoken(e):
                raise
            await cb.answer(ui.toast(e), show_alert=True)
            return
        res = None                                   # профиль сняли между вопросом и нажатием — удалять нечего
    if res is not None and not res.done:
        failed = await _names(agent, list(res.kept))
        await edit(cb, texts.client_delete_partial(target.name, failed), kb.client_delete_retry(target.id))
        await cb.answer(texts.CLIENT_DELETE_PARTIAL_TOAST, show_alert=True)
        return
    await cb.answer()
    await edit(cb, texts.client_deleted_note(target.name, 0 if res is None else len(res.gone)), None)
    await send_menu(cb.message, store, *await pc.list_screen(agent, cb.message.chat.id),
                    keep_id=cb.message.message_id)


__all__ = ["client_delete_apply"]
