"""gwssh.py — «🛡 SSH-доступ» бота шлюза над клиентом агента: раздел, порт, адреса снаружи, фильтр.

Та же механика, что у раздела бота сервера (handlers/settings/sshport.py): ввод порта — диалог,
«тот же» и «занят» — финишер с выбором, итог — первой строкой раздела. Сверх того — отказ экраном
при чужом владельце конфига sshd (он же — ответ `failed{why: foreign_owner}` смены, если владелец
появился между показом и вводом). Раздел читают и правят операции договора шлюза от нажавшего под
ключом события: порядок (сначала таблица, затем sshd) и откат — у модуля шлюза агента. Отказы со
словами — словами реестра (bot/texts/refusals/gw.py); прочие — наверх.

Удаление адреса, включение и выключение фильтра — сразу, без подтверждений: всё отменяется той же
кнопкой; включение — с предупреждением всплывашкой.
"""
from __future__ import annotations

import ipaddress
from typing import Any

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.gw.model import FOREIGN_OWNER
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import GwCB
from awgbot.bot.errors import error_html, error_line, spoken
from awgbot.bot.handlers.common import ask_here, call, cleanup_content, edit_nav, reask, send_menu
from awgbot.bot.inputs import PORT_MAX, parse_uint
from awgbot.bot.roles import GATEWAY
from awgbot.bot.screens import gwbot, with_note
from awgbot.bot.states import GwSshAllow, SshPort
from awgbot.proto.errors import ApiError

from ._router import router

CTX = "set_ssh"


def _owner_refusal(st: dict[str, Any], listening: int | None) -> tuple[str, Any]:
    """Отказ смены порта при чужом владельце конфига sshd."""
    return texts.ssh_owner_refusal(st, listening, GATEWAY), kb.gateway_back_kb("ssh")


async def _lan_addr(agent: Any) -> str:
    """Адрес шлюза в локальной сети — в хвост итога про проброс на роутере; не узнать — без него."""
    try:
        return (await agent.gw.router()).addr or ""
    except ApiError:
        return ""


async def _after(message: Message, agent: Any, store: Any, note: str = "") -> None:
    """Раздел после ввода новым сообщением с итогом первой строкой; служебное (приглашение, ввод,
    переспросы) убирается."""
    await cleanup_content(message.bot, store, message.chat.id)
    text, markup = await gwbot.ssh_parts(agent, message.bot)
    await send_menu(message, store, with_note(text, note), markup)


async def _snap(message: Message, store: Any, name: str, title: str, rows: list[str], back: str,
                shown: int) -> tuple[str, str] | None:
    """Строки итога не влезли — снимком для хвоста «и ещё N»: (имя бота, параметр /start) или
    `None` (хвост текстом)."""
    from awgbot.bot.lists.snapshot import snap_param_sync
    if len(rows) <= shown:
        return None
    param = await call(snap_param_sync, store, name, message.chat.id, "admin", title, list(rows), back)
    return (name, param) if param else None


# ── раздел ───────────────────────────────────────────────────────────────────

@router.callback_query(GwCB.filter(F.action == "ssh"))
async def gw_ssh_section(cb: CallbackQuery, state: FSMContext, agent, store):
    await state.clear()
    await edit_nav(cb, store, *await gwbot.ssh_parts(agent, cb.message.bot))
    await cb.answer()


# ── порт ─────────────────────────────────────────────────────────────────────

@router.callback_query(GwCB.filter(F.action.in_({"ssh_port", "ssh_port_retry"})))
async def gw_ssh_port_ask(cb: CallbackQuery, callback_data: GwCB, state: FSMContext, agent, store):
    st = await gwbot.ssh_view(agent)
    if st.get("owner"):
        # Чужой владелец — отказ сразу по кнопке, без ввода: у целевых машин
        # (OMV) это основной случай, лишний шаг ни к чему.
        await state.clear()
        await edit_nav(cb, store,
                       texts.ssh_owner_refusal(st, None if st.get("sshd_down") else st["port"], GATEWAY, pressed=True),
                       kb.gateway_back_kb("ssh"))
        await cb.answer()
        return
    await state.set_state(SshPort.value)
    if callback_data.action == "ssh_port_retry":
        # с финишера: он остаётся в чате с одной «Скрыть», приглашение — новым
        try:
            await cb.message.edit_reply_markup(reply_markup=kb.hide_only())
        except Exception:                                 # noqa: BLE001
            pass
        sent = await send_menu(cb.message, store, texts.ssh_port_ask(st.get("port"), GATEWAY),
                               kb.cancel_input(CTX), keep_id=cb.message.message_id)   # финишер — с одной «Скрыть»
        # ask_msg — сообщение с «✖️ Отмена»: переспрос снимет кнопку с него (как после ask_here)
        await state.update_data(ctx_kind=CTX, ctx_ref=0, ask_msg=sent)
    else:
        await ask_here(cb, store, state, texts.ssh_port_ask(st.get("port"), GATEWAY), CTX)
    await cb.answer()


@router.callback_query(GwCB.filter(F.action == "ssh_port_back"))
async def gw_ssh_port_back(cb: CallbackQuery, state: FSMContext, agent, store):
    await state.clear()
    try:
        await cb.message.edit_reply_markup(reply_markup=kb.hide_only())
    except Exception:                                     # noqa: BLE001
        pass
    await send_menu(cb.message, store, *await gwbot.ssh_parts(agent, cb.message.bot), keep_id=cb.message.message_id)
    await cb.answer()


@router.message(SshPort.value)
async def gw_ssh_port_received(message: Message, state: FSMContext, agent, store):
    """Число 1–65535; чужой владелец конфига — отказ экраном (гонка: владелец появился между
    показом и вводом); тот же порт и занятый — не ошибка и не переспрос: диалог закрыт, финишер с
    выбором; иначе смена у агента и итог первой строкой раздела."""
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    port = parse_uint(raw, 1, PORT_MAX)
    if port is None:
        await reask(message, store, state, "⚠️ Порт — число от 1 до 65535, попробуй ещё раз")
        return
    st = await gwbot.ssh_view(agent)
    if st.get("owner"):
        await state.clear()
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, *_owner_refusal(st, None if st.get("sshd_down") else st.get("port")))
        return
    if not st.get("sshd_down") and port == int(st.get("port") or 0):
        await state.clear()
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, texts.ssh_port_same(port), kb.gateway_ssh_port_finisher_kb())
        return
    try:
        busy = await agent.gw.ssh_port_busy(port)
    except ApiError as e:
        if not spoken(e):
            raise
        await reask(message, store, state, error_line(e))
        return
    if busy:
        await state.clear()
        await cleanup_content(message.bot, store, message.chat.id)
        await send_menu(message, store, texts.ssh_port_busy(port, "" if busy == "?" else busy),
                        kb.gateway_ssh_port_finisher_kb())
        return
    await state.clear()
    try:
        old = await agent.gw.ssh_port_change(port)
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == FOREIGN_OWNER:
            await cleanup_content(message.bot, store, message.chat.id)
            listening = e.data.get("listening")
            await send_menu(message, store, *_owner_refusal(await gwbot.ssh_view(agent),
                                                            None if listening is None else int(listening)))
            return
        if not spoken(e):
            raise
        # действие не выполнено, ничего не изменилось — ⚠️ (🔴 — состояние объекта)
        await _after(message, agent, store, f"⚠️ Порт не изменён: {error_html(e)}")
        return
    await _after(message, agent, store, texts.gateway_ssh_port_changed(int(old), port, await _lan_addr(agent)))


# ── адреса снаружи ───────────────────────────────────────────────────────────

@router.callback_query(GwCB.filter(F.action == "ssh_add"))
async def gw_ssh_allow_ask(cb: CallbackQuery, state: FSMContext, store):
    await state.set_state(GwSshAllow.value)
    await ask_here(cb, store, state, texts.GW_SSH_ALLOW_ASK, CTX)
    await cb.answer()


@router.message(GwSshAllow.value)
async def gw_ssh_allow_received(message: Message, state: FSMContext, agent, store):
    raw = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    before = await agent.gw.ssh_allow()
    try:
        after = await agent.gw.ssh_allow_add(raw)
    except ApiError as e:
        if not spoken(e):
            raise
        # слова IPv6 уже размечены (адрес моноширинным): error_line это учитывает
        await reask(message, store, state, f"{error_line(e)}. Попробуй ещё раз")
        return
    await state.clear()
    new = [x for x in after if x not in before]
    gone = [x for x in before if x not in after]          # схлопнуто в добавленную подсеть
    from awgbot.bot.texts.gateway import access as ta
    from awgbot.render.esc import esc
    from awgbot.bot.texts.settings.inputs import SSH_ADDED_TITLE, SSH_SHOWN
    back = GwCB(action="ssh").pack()                      # «⬅️ Назад» со снимка — в «🛡 SSH-доступ»
    name = await gwbot.bot_name(message.bot)
    link = await _snap(message, store, name, SSH_ADDED_TITLE, [f"<code>{esc(x)}</code>" for x in new], back, SSH_SHOWN)
    nets_of = absorbing(gone, after)                      # адрес → подсеть из списка, в которую он вошёл
    link_m = await _snap(message, store, name, ta.SSH_MERGED_TITLE,
                         [ta.ssh_merged_row(a, nets_of.get(a, "")) for a in gone], back, SSH_SHOWN)
    nets = list(dict.fromkeys(n for n in nets_of.values() if n))
    await _after(message, agent, store,
                 texts.gateway_ssh_allow_added(new, gone, link, link_m, nets) if new or gone
                 else texts.GW_SSH_ALLOW_ALREADY)


def absorbing(gone: list[str], after: list[str]) -> dict[str, str]:
    """Какая подсеть списка поглотила каждый убранный адрес: {адрес: подсеть}.
    Не разобралось — адрес без подсети (текст скажет «подсеть» без имени)."""
    nets = []
    for x in after:
        try:
            nets.append((x, ipaddress.ip_network(x, strict=False)))
        except ValueError:
            continue
    out: dict[str, str] = {}
    for a in gone:
        try:
            ip = ipaddress.ip_network(a, strict=False)
        except ValueError:
            continue
        for raw, net in nets:
            if ip.version == net.version and ip.subnet_of(net):    # type: ignore[arg-type]
                out[a] = raw
                break
    return out


@router.callback_query(GwCB.filter(F.action.in_({"ssh_del", "ssh_del!", "ssh_on", "ssh_on!",
                                                  "ssh_off", "ssh_off!"})))
async def gw_ssh_action(cb: CallbackQuery, callback_data: GwCB, state: FSMContext, agent, store):
    """Удаление адреса, включение и выключение фильтра — сразу, без подтверждений; номер «➖» —
    по полному списку с меткой адреса: список успел измениться — переспрос, не чужой адрес."""
    await state.clear()
    act = callback_data.action.rstrip("!")
    try:
        if act == "ssh_del":
            st = await gwbot.ssh_view(agent)
            allow = st.get("allow") or []
            num, _dot, tag = (callback_data.val or "").partition(".")
            idx = parse_uint(num)
            if idx is None or idx >= len(allow) or tag != kb.entry_tag(allow[idx]):
                await cb.answer(ui.Toast.list_changed, show_alert=True)
            else:
                await agent.gw.ssh_allow_remove(allow[idx])
                await cb.answer(ui.toast(texts.gateway_ssh_removed(
                    allow[idx], bool(st.get("filter")) and len(allow) == 1)))
        elif act == "ssh_on":
            await agent.gw.ssh_filter_put(True)
            empty = not await agent.gw.ssh_allow()
            await cb.answer(texts.GW_SSH_FILTER_ON_EMPTY_ALERT if empty else texts.GW_SSH_FILTER_ON_ALERT,
                            show_alert=True)
        else:
            await agent.gw.ssh_filter_put(False)
            await cb.answer(texts.GW_SSH_FILTER_OFF, show_alert=True)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
    await edit_nav(cb, store, *await gwbot.ssh_parts(agent, cb.message.bot))


__all__ = ["absorbing", "gw_ssh_action", "gw_ssh_allow_ask", "gw_ssh_allow_received", "gw_ssh_port_ask",
           "gw_ssh_port_back", "gw_ssh_port_received", "gw_ssh_section"]
