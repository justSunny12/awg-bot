"""devacts.py — действия администратора с устройствами над клиентом агента: новое устройство профилю
и место под него, перенос в другой профиль, удаление.

Чтения — пачками экранов (bot/screens/admdevices), действия — операциями агента под ключом нажатия.
Перенос и удаление говорят сторонам сами (агент, событиями после действия): получателю, прежнему
владельцу и прежнему держателю — о переносе, держателю — об удалении. Новое устройство профилю и
место под него владельцу бот пока пишет сам: у первого под словом — ряд выдачи с кнопками устройства,
у второго — одна «Скрыть»; события каталога таких клавиатур не дают.

Отказ действия со словами — словами реестра отказов (bot/texts/refusals); без слов — наверх, как
прежде. Экраны, которые ещё строит прежний слой (главная, карточка профиля, «без профиля»), — мостом
реестра экранов (bot/screens/bridge). Свой роутер — между прежним (handlers/admin/devices.py) и
роутером экранов устройств (devcards): обработчики не пересекаются.
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.agent.devices.model import NO_SEAT
from awgbot.bot import keyboards as kb
from awgbot.bot import screens, texts, ui
from awgbot.bot.callbacks import ClientCB, DelDeviceCB, Menu, ReassignCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.handlers import devsteps
from awgbot.bot.handlers.admin.devcards import card_screen
from awgbot.bot.handlers.common import ask_here, call, cleanup_content, edit, edit_nav, reask, send_menu
from awgbot.bot.inputs import DEVICE_NAME_MAX
from awgbot.bot.notifier import notify_one
from awgbot.bot.screens import admdevices as adm
from awgbot.bot.screens import bridge
from awgbot.bot.states import AdminAddDevice
from awgbot.proto.errors import ApiError

router = Router(name="admin.devacts")
ROLE = "admin"


async def _bot(event: CallbackQuery | Message) -> str:
    """Имя бота для ссылок на профили в текстах."""
    return (await event.bot.me()).username or ""


# ─────────────────────────────────────────────────────────────────────────────
# Устройство профилю: место под него и имя
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(ClientCB.filter(F.action == "add_device_slot"))
async def admin_add_device_slot(cb: CallbackQuery, callback_data: ClientCB, agent, store, state: FSMContext):
    """«➕ Слот и добавить»: лимит профиля = занято + 1 (если всё занято), затем ввод имени."""
    found = await adm.seats(agent, callback_data.client_id)
    if found is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    used, limit, prof = found
    if limit != 0 and used >= limit:
        try:
            await agent.users.limit_put(prof.id, used + 1)
        except ApiError as e:
            if not adm.no_profile(e):                 # профиля нет — записывать некуда, как прежде
                raise
        if not prof.admin:                            # себе администратор добавляет иначе
            tg = await adm.account(agent, prof.id)
            if tg:
                await notify_one(cb.bot, tg, texts.limit_changed_notice(limit, used + 1))
        limit = used + 1
    client = adm.owner_of(prof)
    await state.set_state(AdminAddDevice.name)
    await ask_here(cb, store, state, texts.add_device_prompt_admin(client, used, limit),
                   "cl", client.id, client_id=client.id)
    await cb.answer()


@router.message(AdminAddDevice.name)
async def admin_add_device_name(message: Message, agent, store, state: FSMContext):
    name = (message.text or "").strip()
    await call(store.add_content_msg_id, message.chat.id, message.message_id)
    if not name:
        await reask(message, store, state, texts.NAME_EMPTY)
        return
    if len(name) > DEVICE_NAME_MAX:                   # договор длиннее не примет — переспросить словами
        await reask(message, store, state, texts.name_too_long(DEVICE_NAME_MAX))
        return
    data = await state.get_data()
    await state.clear()
    found = await adm.seats(agent, int(data["client_id"])) if data.get("client_id") else None
    if found is None:
        await bridge.back_to_context(message, store, {}, ROLE)
        return
    prof = found[2]
    try:
        created = await agent.devices.add(prof.id, name)
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == NO_SEAT:
            await bridge.back_to_context(message, store, data, ROLE, note=texts.LIMIT_REACHED_RACE)
            return
        if not spoken(e):
            raise
        await bridge.back_to_context(message, store, data, ROLE, note=error_line(e))
        return
    # пользователю — уведомление с рядом выдачи; себе администратор добавляет иначе
    if not prof.admin:
        used, now, sides = await agent.batch(agent.devices.count.call(prof.id), agent.users.get.call(prof.id),
                                             agent.devices.parties.call(created.id))
        tg = adm.owner_of(now, sides.owner).tg_id
        if tg:
            await notify_one(message.bot, tg, texts.reassign_recipient_notice(name, int(used), int(now.device_limit)),
                             reply_markup=kb.added_by_admin(created.id))
    await bridge.back_to_context(message, store, data, ROLE,
                                 note=texts.device_created_admin(name, adm.owner_of(prof), await _bot(message)))


# ─────────────────────────────────────────────────────────────────────────────
# Перенос в другой профиль
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(ReassignCB.filter(F.stage == "go"))
async def device_reassign_apply(cb: CallbackQuery, callback_data: ReassignCB, agent, store):
    """Есть место — сразу; иначе вопрос про слот."""
    found = await adm.seats(agent, callback_data.client_id)
    if found is None:
        await cb.answer(ui.Toast.no_profile, show_alert=True)
        return
    used, limit, prof = found
    if limit != 0 and used >= limit:
        await edit(cb, texts.reassign_slot_ask(adm.owner_of(prof), await _bot(cb)),
                   kb.reassign_addslot(callback_data.device_id, callback_data.client_id))
        await cb.answer()
        return
    await _do_reassign(cb, agent, store, callback_data.device_id, callback_data.client_id, add_slot=False)


@router.callback_query(ReassignCB.filter(F.stage == "slot_yes"))
async def device_reassign_slot_yes(cb: CallbackQuery, callback_data: ReassignCB, agent, store):
    await _do_reassign(cb, agent, store, callback_data.device_id, callback_data.client_id, add_slot=True)


async def _do_reassign(cb: CallbackQuery, agent, store, device: int, profile: int, *, add_slot: bool) -> None:
    # имя и прежний владелец — до переноса: итог называет, откуда устройство ушло
    before = await adm.side(agent, device)
    try:
        moved = await agent.devices.move(device, profile, add_slot, notify=True)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    await cb.answer("Перенесено")      # итог — первой строкой карточки ниже
    # итог первой строкой карточки устройства на новом месте
    owner = adm.owner_of(await agent.users.get(profile))
    name = before.device.name if before is not None else moved.device.name
    note = texts.reassigned_note(name, owner, await _bot(cb), donor=before.owner if before is not None else None)
    parts = await card_screen(cb, agent, device)
    if parts is None:
        await edit_nav(cb, store, note, kb.to_menu())
        return
    text, markup = parts
    await edit(cb, screens.with_note(text, note), markup)


# ─────────────────────────────────────────────────────────────────────────────
# Удаление (вопрос — devcards)
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(DelDeviceCB.filter(F.stage == "confirm"))
async def admin_del_confirm(cb: CallbackQuery, callback_data: DelDeviceCB, agent, store):
    found = await adm.side(agent, callback_data.device_id)
    if found is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    dev = found.device
    back = adm.back_target(found.owner)
    if not await devsteps.remove(cb, agent, dev.id):
        return
    await cb.answer()
    # итог — первой строкой экрана, откуда пришли (как у владельца и гостя):
    # свои устройства, профиль или «без профиля»
    note = texts.device_deleted_note(dev)
    kind, ref = ("devices", 0)
    if back.startswith(Menu.__prefix__ + ":unassigned"):
        kind = "unassigned"
    elif back.startswith(ClientCB.__prefix__ + ":"):
        kind, ref = "cl", dev.client_id
    parts = await bridge.render(cb.message, kind, ref, role=ROLE)
    if parts is None:
        # экрана нет — итог остаётся следом, главная — новым сообщением
        await edit(cb, note, None)
        await cleanup_content(cb.bot, store, cb.message.chat.id)
        main = await bridge.main_parts(cb.message, ROLE)
        if main is not None:
            await send_menu(cb.message, store, *main, keep_id=cb.message.message_id)
        return
    await cleanup_content(cb.bot, store, cb.message.chat.id, keep=cb.message.message_id)
    text, markup = parts
    await edit(cb, screens.with_note(text, note), markup)


__all__ = ["admin_add_device_name", "admin_add_device_slot", "admin_del_confirm", "device_reassign_apply",
           "device_reassign_slot_yes", "router"]
