"""rfaccess.py — часть роутера условной маршрутизации (handlers/routing.py): «🇷🇺 РФ-доступ» профиля
и «📋 Свои сайты» над клиентом агента.

Обработчики — на роутере маршрутизации и регистрируются там, где стояли (handlers/routing.py
импортирует этот модуль на их месте): нажатия — те же фильтры, ввод «➕ Сайт» — после команд,
которые ввод сбрасывают. Чтения — пачкой экрана (bot/screens/rfaccess), действия — операциями
агента под ключом нажатия.

Профиль для действия берётся в ОДНОМ месте (rfaccess.subject_of): пользователь и гость — свой,
чужой номер в кнопке он подставить не может; администратор — названный кнопкой. Доступен ли
раздел профилю, проверяется на КАЖДОМ действии: разрешение могли отозвать, пока у человека открыт
экран со старыми кнопками.

Тумблеры ничего не применяют: отметки живут в данных диалога (handlers/pick), применяет
«✅ Применить» одной операцией; «⬅️ Назад» уводит без сохранения. Конфиг устройства от
переключения не меняется — ни перевыпуска ссылок, ни предупреждений.
"""
from __future__ import annotations

from typing import Any

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.routing.model import DeviceSwitch
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.errors import error_text, spoken
from awgbot.bot.handlers import pick
from awgbot.bot.handlers.common import ask_here, call, edit
from awgbot.bot.handlers.routing import router
from awgbot.bot.screens import bridge
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import rfaccess as rf
from awgbot.bot.states import RoutingDomains
from awgbot.proto.errors import ApiError


async def _refuse(cb: CallbackQuery, who) -> None:
    """Раздел профилю не доступен: администратору — причина и следующий шаг, прочим — «позже»."""
    await cb.answer(texts.ROUTING_NOT_ALLOWED_ADMIN if rf.is_admin(who) else texts.ROUTING_UNAVAILABLE,
                    show_alert=True)


async def _open(cb: CallbackQuery, agent, who, ref: int) -> rf.Section | None:
    """Раздел профиля, если он ему доступен; иначе — отказ всплывашкой и `None`."""
    sec = await rf.section(agent, rf.subject_of(who, ref))
    if sec is None or not sec.visible:
        await _refuse(cb, who)
        return None
    return sec


async def _allowed(cb: CallbackQuery, agent, who, ref: int):
    """(профиль, его номер) перед действием со списком; доступ не виден — отказ и `None`."""
    got = await rf.visible(agent, rf.subject_of(who, ref))
    if got is None or not got[1].visible:
        await _refuse(cb, who)
        return None
    return got[0]


async def _show(cb: CallbackQuery, who, sec: rf.Section, state) -> None:
    """Раздел на месте сообщения: отметки экрана — из данных диалога, иначе сохранённые."""
    marks = await pick.load(state, rf.scope(int(sec.profile.id)), sec.saved())
    await edit(cb, *rf.section_parts(sec, who, cb.message.chat.id, marks, bridge.bot_username()))


async def _sites(cb: CallbackQuery, agent, profile: int) -> None:
    got = await rf.sites(agent, profile)
    await edit(cb, *rf.sites_parts(profile, got[1] if got is not None else [], cb.message.chat.id))


@router.callback_query(RoutingCB.filter(F.action.in_(("panel", "devs"))))
async def routing_panel(cb: CallbackQuery, callback_data: RoutingCB, agent, who, state: FSMContext):
    """Вход в раздел: отметки — с сохранённого (прежний выбор, если был, сброшен);
    возврат из вложенного экрана (tag="back") — с неприменёнными отметками."""
    sec = await _open(cb, agent, who, callback_data.ref)
    if sec is None:
        return
    if callback_data.tag == "back":
        await pick.clear_keep(state)
    else:
        await state.clear()
    await _show(cb, who, sec, state)
    await cb.answer()


@router.callback_query(RoutingCB.filter(F.action == "page"))
async def routing_panel_page(cb: CallbackQuery, callback_data: RoutingCB, agent, who, state: FSMContext):
    """Листание раздела: тот же экран с отметками как есть."""
    sec = await _open(cb, agent, who, callback_data.ref)
    if sec is None:
        return
    await _show(cb, who, sec, state)
    await cb.answer()


@router.callback_query(RoutingCB.filter(F.action == "lent"))
async def routing_lent_row(cb: CallbackQuery):
    await cb.answer(ui.Toast.held_by_other, show_alert=True)


@router.callback_query(RoutingCB.filter(F.action == "dev"))
async def routing_device_toggle(cb: CallbackQuery, callback_data: RoutingCB, agent, who, state: FSMContext):
    """Отметить одно устройство — только на экране; применит «✅ Применить».
    В ref — устройство; профиль раздела — его субъект (держатель у переданного)."""
    dev = await dv.device(agent, callback_data.ref)
    if dev is None:
        await cb.answer(texts.ROUTING_UNAVAILABLE, show_alert=True)
        return
    subject = int(dev.holder) if dev.holder is not None else int(dev.profile)
    if not rf.is_admin(who) and subject != dv.profile_of(who):
        await cb.answer(texts.ROUTING_UNAVAILABLE, show_alert=True)
        return
    if rf.is_admin(who) and dev.holder is not None:
        await cb.answer(ui.Toast.held_by_other, show_alert=True)
        return
    sec = await _open(cb, agent, who, subject)
    if sec is None:
        return
    marks = await pick.load(state, rf.scope(subject), sec.saved())
    if int(dev.id) in marks:
        marks[int(dev.id)] = not marks[int(dev.id)]
    await pick.store(state, rf.scope(subject), marks)
    await _show(cb, who, sec, state)
    await cb.answer()


@router.callback_query(RoutingCB.filter(F.action == "all"))
async def routing_all_toggle(cb: CallbackQuery, callback_data: RoutingCB, agent, who, state: FSMContext):
    """«Все устройства»: ☑️ — отметить все; ✅ (отмечены все) — снять все.
    Только отметки — применит «✅ Применить»."""
    sec = await _open(cb, agent, who, callback_data.ref)
    if sec is None:
        return
    saved = sec.saved()
    if not saved:
        await cb.answer(ui.Toast.no_devices_yet, show_alert=True)
        return
    area = rf.scope(int(sec.profile.id))
    await pick.store(state, area, pick.toggle_all(await pick.load(state, area, saved)))
    await _show(cb, who, sec, state)
    await cb.answer()


@router.callback_query(RoutingCB.filter(F.action == "apply"))
async def routing_apply(cb: CallbackQuery, callback_data: RoutingCB, agent, who, state: FSMContext):
    """«✅ Применить»: отличия отметок от сохранённого — одной операцией агента;
    отметок своего экрана нет (кнопка из старого сообщения) — отказ."""
    sec = await _open(cb, agent, who, callback_data.ref)
    if sec is None:
        return
    pid = int(sec.profile.id)
    saved = sec.saved()
    marks = await pick.pending(state, rf.scope(pid))
    changes = pick.changed(marks, saved) if marks is not None else {}
    if not changes:
        await pick.drop(state)
        await _show(cb, who, sec, state)
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    try:
        await agent.routing.subject_put(pid, [DeviceSwitch(device=i, on=on) for i, on in changes.items()])
    except ApiError as e:
        if not spoken(e):
            raise
        await pick.drop(state)
        fresh = await rf.section(agent, pid)
        if fresh is not None:
            await _show(cb, who, fresh, state)
        await cb.answer(ui.toast(error_text(e)), show_alert=True)
        return
    await pick.drop(state)
    fresh = await rf.section(agent, pid)
    if fresh is not None:
        await _show(cb, who, fresh, state)
    names = {d.id: d.name for d in sec.devices}
    await cb.answer(ui.toast(texts.routing_devices_toast({names[i]: on for i, on in changes.items()})))


# ── свои сайты ───────────────────────────────────────────────────────────────

@router.callback_query(RoutingCB.filter(F.action == "sites"))
async def routing_sites(cb: CallbackQuery, callback_data: RoutingCB, agent, who, state: FSMContext):
    pid = rf.subject_of(who, callback_data.ref)
    got = await rf.sites(agent, pid)
    if got is None or not got[0].visible or pid is None:
        await _refuse(cb, who)
        return
    await pick.clear_keep(state)                       # вложенный экран: отметки раздела ждут возврата
    await edit(cb, *rf.sites_parts(pid, got[1], cb.message.chat.id))
    await cb.answer()


@router.callback_query(RoutingCB.filter(F.action == "add"))
async def routing_add_start(cb: CallbackQuery, callback_data: RoutingCB, agent, who, store, state: FSMContext):
    profile = await _allowed(cb, agent, who, callback_data.ref)
    if profile is None:
        return
    await state.set_state(RoutingDomains.value)
    # чей список пополняем, помнит диалог: у администратора контекст — не он сам;
    # куда вернуться по «Отмене» и итогу — откуда пришли: раздел или «Сайты»
    origin = "rf" if callback_data.tag == "panel" else "sites"
    await ask_here(cb, store, state, texts.ROUTING_ADD_PROMPT, origin, int(profile.id), rt_client=int(profile.id))
    await cb.answer()


async def _rejected_snap(store, chat: int, role: str, rejected: list, profile: int) -> str:
    """Отказов по какой-то причине больше показанных — все отказы снимком; «⬅️ Назад» — к списку
    сайтов. Параметр ссылки на снимок или пусто."""
    from awgbot.bot.lists.snapshot import snap_param_sync
    from awgbot.bot.texts.routing import access as ta
    if not any(len(raws) > ta.REJECTED_SHOWN for raws in ta.rejected_by_reason(rejected).values()):
        return ""
    got: str = await call(snap_param_sync, store, bridge.bot_username(), chat, role, ta.REJECTED_TITLE,
                          ta.rejected_rows(rejected), RoutingCB(action="sites", ref=profile).pack(), False, None, 0)
    return got


@router.message(RoutingDomains.value)
async def routing_add_apply(message: Message, agent, who, store, state: FSMContext) -> None:
    """Приём пачки: итог — первыми строками экрана, приглашение и вставленный список убираются."""
    from awgbot.bot.texts.refusals import routing as words
    data: dict[str, Any] = await state.get_data()
    pid = rf.subject_of(who, int(data.get("rt_client") or 0))
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    await pick.clear_keep(state)                       # ввод закрыт, неприменённые отметки раздела — нет
    role = rf.role_of(who)
    got = await rf.visible(agent, pid)
    # та же проверка, что и на кнопках: разрешение могли отозвать во время ввода
    if got is None or not got[1].visible:
        await bridge.back_to_context(message, store, {}, role, note="⚠️ " + texts.ROUTING_UNAVAILABLE)
        return
    profile = got[0]
    res = await agent.routing.domains_add(int(profile.id), [message.text or ""])
    rejected = [(r.entry, words.reason(r.why)) for r in res.refused]
    snap = await _rejected_snap(store, message.chat.id, role, rejected, int(profile.id))
    report = texts.routing_add_report(list(res.added), rejected, int(res.over_limit), int(res.limit),
                                      owner=rf.foreign(who, profile), bot_username=bridge.bot_username(), snap=snap,
                                      routed_now=int(res.routed_now))
    await bridge.back_to_context(message, store, data, role, note=report, state=state)


@router.callback_query(RoutingCB.filter(F.action == "del"))
async def routing_delete(cb: CallbackQuery, callback_data: RoutingCB, agent, who):
    """Удаление по позиции в показанном списке — сразу, итог всплывашкой.
    Адрес в данные кнопки не влезает (64 байта), поэтому носим индекс и
    перечитываем список: изменился — ничего не удаляем наугад."""
    pid = rf.subject_of(who, callback_data.ref)
    got = await rf.sites(agent, pid)
    if got is None or not got[0].visible or pid is None:
        await _refuse(cb, who)
        return
    domains = got[1]
    idx = callback_data.idx
    if not (0 <= idx < len(domains)) or callback_data.tag != kb.entry_tag(domains[idx]):
        await cb.answer(ui.Toast.list_changed, show_alert=True)
        await edit(cb, *rf.sites_parts(pid, domains, cb.message.chat.id))
        return
    removed = domains[idx]
    await agent.routing.domain_remove(pid, removed)
    await cb.answer(texts.routing_domain_removed(removed))
    await _sites(cb, agent, pid)


@router.callback_query(RoutingCB.filter(F.action == "clear"))
async def routing_clear_ask(cb: CallbackQuery, callback_data: RoutingCB, agent, who):
    pid = rf.subject_of(who, callback_data.ref)
    got = await rf.sites(agent, pid)
    if got is None or not got[0].visible or pid is None:
        await _refuse(cb, who)
        return
    await edit(cb, texts.routing_clear_ask(len(got[1])), kb.routing_clear_confirm(pid))
    await cb.answer()


@router.callback_query(RoutingCB.filter(F.action == "clear_yes"))
async def routing_clear_apply(cb: CallbackQuery, callback_data: RoutingCB, agent, who):
    profile = await _allowed(cb, agent, who, callback_data.ref)
    if profile is None:
        return
    pid = int(profile.id)
    n = await agent.routing.domains_clear(pid)
    await _sites(cb, agent, pid)
    await cb.answer(f"Убрано сайтов: {n}" if n else "Список и так был пуст")


__all__ = ["routing_add_apply", "routing_add_start", "routing_all_toggle", "routing_apply", "routing_clear_apply",
           "routing_clear_ask", "routing_delete", "routing_device_toggle", "routing_lent_row", "routing_panel",
           "routing_panel_page", "routing_sites"]
