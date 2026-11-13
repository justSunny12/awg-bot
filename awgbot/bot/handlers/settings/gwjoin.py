"""gwjoin.py — подключение шлюза командой в чате бота сервера AWG: сообщение
подключения (ждём, подключился, с двух адресов), ввод кода (приглашение,
не тот формат, не совпал, попытки кончились, верный), отмена и её
подтверждение у замены, срок, «Не актуально», итог «шлюз подключён».

Сообщение подключения — обычное сообщение, не живое меню: его правит ход
сопряжения, и навигация по боту не должна снимать с него «✏️ Ввести код».
Ввод кода относится только к заявке нажатой кнопки: слот и id
сопряжения — в данных диалога.

Над клиентом агента: команда, сообщение подключения, код и отмена — операции модуля слотов от
telegram:<номер> под ключом события; шаги сессии сопряжения (шлюзу «код не совпал», секреты после
верного кода, отказ и возврат линка, слушатель на адресе заявки) делают тела операций. Запись
сопряжения для текстов — вид договора словарём прежней сборки (bot/screens/join). Правку сообщения
по ходу сопряжения (шлюз подключился, срок, итог) зовёт слушатель канала вне события —
gwjoinhook.py.
"""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.slots.model import JOINED, BotChoice
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot.callbacks import GwJoinCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers.common import ask_next, ask_tracked, cleanup_content, edit
from awgbot.bot.screens import bridge
from awgbot.bot.screens import join as view
from awgbot.bot.screens import slots as sc
from awgbot.bot.screens.profiles import bot_name
from awgbot.bot.states import GatewayJoinCode
from awgbot.bot.texts.routing import join as jt
from awgbot.proto.errors import ApiError

from . import slotcards
from ._router import router

_OPEN = ("waiting", "connected")
_JID_LEN = 16                                             # номер заявки — 8 байт в hex (кнопка чужого вида — заявки нет)


def _CANCEL():
    """«✖️ Отмена» под приглашением кода — ввод сброшен, на месте приглашения
    «🛰 Шлюзы»; сообщение подключения остаётся как было."""
    return kb.cancel_input("set_rt", 0)


async def _bot() -> str:
    """Имя бота для ссылки на карточку слота: у самого бота (`bot.me()`), бот — из данных события."""
    return await bot_name(bridge.get("bot"))


def _known(slot: int, jid: str) -> bool:
    """Слот и заявка — того вида, что у договора; иначе заявки нет."""
    return sc.numbered(slot) and len(str(jid)) == _JID_LEN


async def _rec(agent, slot: int, jid: str):
    """Запись сопряжения слота, если это заявка `jid`; иначе `None`."""
    if not _known(slot, jid):
        return None
    rec = await agent.slots.join(int(slot))
    return rec if rec is not None and rec.join == jid else None


async def gwjoin_go(message: Message, agent, *, device_id: int | None = None, slot: int = 0,
                    same: bool = False, no_bot: bool = False) -> None:
    """Выпустить команду подключения и прислать сообщение подключения. no_bot —
    администратор выбрал «Без бота»: решение едет с заявкой и пишется слоту
    верным кодом."""
    kind = "new" if not slot else ("same" if same else "replace")
    try:
        got = await agent.slots.join_issue(kind, slot or None, device_id, BotChoice(token=None, keep=not no_bot))
    except ApiError as e:
        if not spoken(e):
            raise
        await message.answer(error_line(e), reply_markup=kb.settings_back("rt"))
        return
    st = view.legacy(got.rec)
    if got.stale is not None:
        await view.edit_msg(message.bot, {"msg": [got.stale.chat, got.stale.message]}, jt.JOIN_STALE,
                            kb.gwjoin_final())
    sent = await message.answer(jt.join_message(st, got.command),
                                reply_markup=kb.gwjoin_message(st["slot"], st["id"], replace=st.get("kind") != "new"))
    await agent.slots.join_message(st["slot"], sent.chat.id, sent.message_id)


# ── кнопки сообщения подключения ─────────────────────────────────────────────

@router.callback_query(GwJoinCB.filter(F.action == "code"))
async def gwjoin_code_ask(cb: CallbackQuery, callback_data: GwJoinCB, agent, store, state: FSMContext):
    how = await agent.slots.join_wait(callback_data.slot, callback_data.jid) \
        if _known(callback_data.slot, callback_data.jid) else "gone"
    if how == "wait":
        await cb.answer(ui.toast(jt.JOIN_CODE_WAIT), show_alert=True)
        return
    if how != "ask":
        await cb.answer(ui.toast(jt.JOIN_GONE), show_alert=True)
        return
    await cb.answer()
    await state.set_state(GatewayJoinCode.value)
    await state.update_data(gwjoin_slot=callback_data.slot, gwjoin_id=callback_data.jid)
    await ask_next(cb.message, store, state, jt.JOIN_CODE_PROMPT, _CANCEL())


@router.message(GatewayJoinCode.value)
async def gwjoin_code_received(message: Message, state: FSMContext, agent, store):
    text = message.text or ""
    try:
        await message.delete()                            # ввод админа — из чата прочь
    except Exception:                                     # noqa: BLE001
        pass
    data = await state.get_data()
    slot, jid = int(data.get("gwjoin_slot") or 0), str(data.get("gwjoin_id") or "")
    if _known(slot, jid):
        try:
            res = await agent.slots.join_code(slot, jid, text)
        except ApiError as e:
            if not spoken(e):
                raise
            # ввод уже удалён — без ответа диалог выглядел бы повисшим; состояние
            # остаётся: отказ не окончательный (замок, база), код можно прислать снова
            await ask_next(message, store, state, error_line(e), _CANCEL())
            return
        result, left, rec, err = res.result, int(res.left), res.rec, res.revert
    else:
        result, left, rec, err = "gone", 0, None, ""
    if result == "format":
        await ask_next(message, store, state, jt.JOIN_CODE_FORMAT, _CANCEL())
        return
    if result == "wrong":
        await ask_next(message, store, state, jt.join_code_wrong(left), _CANCEL())   # шлюзу — телом операции
        return
    if result == "wait":
        # сессии сопряжения сейчас нет (шлюз переподключается — на его экране будет новый код):
        # ввод остаётся открытым, новый код принимается без нового нажатия «✏️ Ввести код»
        await ask_next(message, store, state, jt.JOIN_CODE_WAIT_RETRY, _CANCEL())
        return
    await state.clear()
    await cleanup_content(message.bot, store, message.chat.id)     # приглашение и переспросы — прочь
    st = view.legacy(rec, await _bot()) if rec is not None else {}
    if result == "ok":
        # «⬅️ В меню» — сообщение не тупик; итог «шлюз подключён» заменит его сам
        await view.edit_msg(message.bot, st, jt.join_accepted(st), kb.gwjoin_final())
        return
    if result in ("refused", "expired"):
        # закрыто телом операции: отказ шлюзу и возврат линка; не вернулся — честно, такт повторит
        if err:
            text = jt.join_revert_failed(st, err)
        else:
            text = jt.join_refused(st) if result == "refused" else jt.join_expired(st)
        await view.edit_msg(message.bot, st, text, kb.gwjoin_final())
        return
    await ask_tracked(message, store, jt.JOIN_GONE)


def _on_join_message(cb: CallbackQuery, st: dict) -> bool:
    msg = st.get("msg") or []
    return len(msg) == 2 and cb.message is not None and int(msg[1]) == cb.message.message_id


@router.callback_query(GwJoinCB.filter(F.action == "cancel"))
async def gwjoin_cancel(cb: CallbackQuery, callback_data: GwJoinCB, agent, store, state: FSMContext):
    rec = await _rec(agent, callback_data.slot, callback_data.jid)
    if rec is None or rec.state not in _OPEN:
        await cb.answer(ui.toast(jt.JOIN_GONE), show_alert=True)
        return
    if rec.kind in ("replace", "same"):
        await cb.answer()
        # подтверждение — на самом сообщении подключения: вопрос «отменить замену?» и
        # «⬅️ Отмена» · «↩️ Отменить замену»; «⬅️ Отмена» вернёт сообщение
        st = view.legacy(rec, await _bot())
        await view.edit_msg(cb.bot, st, jt.join_cancel_ask(st), kb.gwjoin_cancel_confirm(st["slot"], st["id"]))
        return
    await _cancel(cb, callback_data, agent, store, state)


@router.callback_query(GwJoinCB.filter(F.action == "cancel_yes"))
async def gwjoin_cancel_yes(cb: CallbackQuery, callback_data: GwJoinCB, agent, store, state: FSMContext):
    await _cancel(cb, callback_data, agent, store, state)


@router.callback_query(GwJoinCB.filter(F.action == "cancel_no"))
async def gwjoin_cancel_no(cb: CallbackQuery, callback_data: GwJoinCB, agent):
    """Диалог отмены замены закрыт: сообщение подключения — как было."""
    rec = await _rec(agent, callback_data.slot, callback_data.jid)
    if rec is None or rec.state not in _OPEN:
        await cb.answer(ui.toast(jt.JOIN_GONE), show_alert=True)
        return
    await cb.answer()
    cmd = await agent.slots.join_command(rec.slot, rec.join)
    if not cmd:
        return
    st = view.legacy(rec)
    event = "connected" if rec.state == "connected" else ""
    await view.edit_msg(cb.bot, st, jt.join_message(st, cmd, event=event),
                        kb.gwjoin_message(st["slot"], st["id"], replace=st.get("kind") != "new"))


async def _cancel(cb: CallbackQuery, callback_data: GwJoinCB, agent, store, state: FSMContext) -> None:
    # можно ли отменить — до долгого закрытия (отказ шлюзу и возврат линка идут скриптом): нажатие
    # отвечается сразу, как прежде, а не после возврата
    rec = await _rec(agent, callback_data.slot, callback_data.jid)
    if rec is None or rec.state not in (*_OPEN, "closing"):
        await cb.answer(ui.toast(jt.JOIN_GONE), show_alert=True)      # не молчим
        return
    await cb.answer()
    data = await state.get_data()
    if str(data.get("gwjoin_id") or "") == rec.join:
        # ввод кода к этой заявке был открыт — сброшен вместе с ней
        await state.clear()
        await cleanup_content(cb.bot, store, cb.message.chat.id)
    try:
        got = await agent.slots.join_cancel(rec.slot, rec.join)   # интерфейс под токен — сразу, не по сроку
    except ApiError as e:
        if e.data.get("why") != JOINED:                   # код ввели между проверкой и отменой — отменять нечего
            raise
        got = None
    if got is None:
        return
    st = view.legacy(got.rec, await _bot())
    text = jt.join_revert_failed(st, got.revert) if got.revert else jt.join_cancelled(st)
    await view.edit_msg(cb.bot, st, text, kb.gwjoin_final())
    if not _on_join_message(cb, st):
        # отменили с экрана «Шлюзы»: экран — заново, уже без строки
        await edit(cb, *await slotcards.list_screen(agent, cb.message.chat.id))


__all__ = ["gwjoin_go"]
