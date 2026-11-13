"""sshport.py — «🅿️ Порт» раздела «🛡 SSH-доступ» сервера AWG над клиентом агента.

Приглашение, приём номера и финишер «тот же / занят» читают раздел пачкой (bot/screens/firewall),
меняют порт операцией агента `sshaccess.port_change` от нажавшего под ключом события: порядок
(сначала настройка, затем sshd) и откат — у модуля. Проверки до вызова — те же, что прежде: номер
1–65535, чужой владелец конфига sshd — отказ экраном, тот же порт и занятый — финишер с выбором, а
не переспрос. Отказ со словами — словами реестра отказов (bot/texts/refusals/sshaccess.py) первой
строкой раздела; чужой владелец, появившийся между показом и вводом, — тем же экраном отказа.

Обработчики регистрируются на роутер раздела настроек раньше общего ввода значения (`edit_value`):
тот ловит любой act == "edit", а ключ "port" — не настройка, а действие с проверками. Порядок
держит импорт этого файла из inputs.py на прежнем месте.
"""
from __future__ import annotations

from typing import Any

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.agent.sshaccess.model import FOREIGN_OWNER
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import SetCB
from awgbot.bot.errors import error_html, error_line, spoken
from awgbot.bot.handlers.common import ask_here, call, cleanup_content, edit, reask, send_menu
from awgbot.bot.inputs import PORT_MAX, parse_uint
from awgbot.bot.roles import MAIN
from awgbot.bot.screens import firewall as fws
from awgbot.bot.screens import with_note
from awgbot.bot.states import SshPort
from awgbot.proto.errors import ApiError

from ._router import router

SEC = "fw"
CTX = f"set_{SEC}"


async def _bot_name(bot: Any) -> str:
    """Имя бота для ссылки «Не резолвятся» — из `getMe` (aiogram помнит ответ)."""
    me = await bot.me()
    return str(me.username or "")


async def _view(agent: Any, bot: Any) -> dict[str, Any]:
    return await fws.view(agent, await _bot_name(bot))


def _owner_refusal(st: dict[str, Any], listening: int | None) -> tuple[str, Any]:
    """Отказ смены порта при чужом владельце конфига sshd; порт sshd не назван — из вида раздела."""
    return (texts.ssh_owner_refusal(st, st.get("listening") if listening is None else listening, MAIN),
            kb.settings_back(SEC))


async def _after(message: Message, agent: Any, store: Any, note: str = "") -> None:
    """Раздел после ввода новым сообщением с итогом первой строкой; служебное (приглашение, ввод,
    переспросы) убирается."""
    await cleanup_content(message.bot, store, message.chat.id)
    text, markup = fws.parts(await _view(agent, message.bot), message.chat.id)
    await send_menu(message, store, with_note(text, note), markup)


# ── приглашение ──────────────────────────────────────────────────────────────
@router.callback_query(SetCB.filter((F.sec == SEC) & (F.act == "edit") & (F.key == "port")))
async def ssh_port_ask(cb: CallbackQuery, state: FSMContext, agent, store):
    st = await _view(agent, cb.bot)
    if st.get("owner"):
        # конфигом sshd владеет другая программа — отказ сразу по кнопке
        await state.clear()
        await edit(cb, texts.ssh_owner_refusal(st, st.get("listening"), MAIN, pressed=True), kb.settings_back(SEC))
        await cb.answer()
        return
    await state.set_state(SshPort.value)
    await ask_here(cb, store, state, texts.ssh_port_ask(st.get("ssh_port"), MAIN), CTX)
    await cb.answer()


# ── приём номера ─────────────────────────────────────────────────────────────
@router.message(SshPort.value)
async def ssh_port_received(message: Message, state: FSMContext, agent, store):
    """Число 1–65535; чужой владелец конфига — отказ экраном (гонка: владелец появился между
    показом и вводом); тот же порт и занятый — не ошибка и не переспрос: диалог закрыт, финишер с
    выбором; иначе смена у агента и итог первой строкой раздела."""
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    port = parse_uint(raw, 1, PORT_MAX)
    if port is None:
        await reask(message, store, state, "⚠️ Порт — число от 1 до 65535, попробуй ещё раз")
        return
    st = await _view(agent, message.bot)
    if st.get("owner"):
        await state.clear()
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, *_owner_refusal(st, None if st.get("sshd_down") else st.get("ssh_port")))
        return
    if not st.get("sshd_down") and port == int(st.get("ssh_port") or 0):
        await state.clear()
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, texts.ssh_port_same(port), kb.ssh_port_finisher())
        return
    try:
        busy = await agent.sshaccess.port_busy(port)
    except ApiError as e:
        if not spoken(e):
            raise
        await reask(message, store, state, error_line(e))
        return
    if busy:
        await state.clear()
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, texts.ssh_port_busy(port, "" if busy == "?" else busy), kb.ssh_port_finisher())
        return
    await state.clear()
    try:
        old = await agent.sshaccess.port_change(port)
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == FOREIGN_OWNER:
            await cleanup_content(message.bot, store, message.chat.id)
            listening = e.data.get("listening")
            await send_menu(message, store, *_owner_refusal(await _view(agent, message.bot),
                                                            None if listening is None else int(listening)))
            return
        if not spoken(e):
            raise
        # действие не выполнено, ничего не изменилось — ⚠️ (🔴 — состояние объекта)
        await _after(message, agent, store, f"⚠️ Порт не изменён: {error_html(e)}")
        return
    await _after(message, agent, store, texts.ssh_port_changed(int(old), port))


# ── финишер «тот же / занят» ─────────────────────────────────────────────────
@router.callback_query(SetCB.filter((F.sec == SEC) & (F.act == "do") & F.key.in_({"port_retry", "port_back"})))
async def ssh_port_finisher_action(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, agent, store):
    """Кнопки финишера: финишер остаётся в чате с одной «Скрыть», дальше — новое приглашение или
    раздел новым сообщением."""
    try:
        await cb.message.edit_reply_markup(reply_markup=kb.hide_only())
    except Exception:                                     # noqa: BLE001
        pass
    if callback_data.key == "port_retry":
        await state.set_state(SshPort.value)
        st = await _view(agent, cb.bot)
        sent = await send_menu(cb.message, store, texts.ssh_port_ask(st.get("ssh_port"), MAIN),
                               kb.cancel_input(CTX), keep_id=cb.message.message_id)   # финишер — с одной «Скрыть»
        # экран-контекст и сообщение с «✖️ Отмена»: переспрос несёт кнопку и снимает её с этого приглашения
        await state.update_data(ctx_kind=CTX, ctx_ref=0, ask_msg=sent)
    else:
        await send_menu(cb.message, store, *fws.parts(await _view(agent, cb.bot), cb.message.chat.id),
                        keep_id=cb.message.message_id)
    await cb.answer()


__all__ = ["ssh_port_ask", "ssh_port_finisher_action", "ssh_port_received"]
