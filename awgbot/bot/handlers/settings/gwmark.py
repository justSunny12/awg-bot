"""gwmark.py — подключение шлюза: выбор устройства, новое устройство, «🔁 Настроить заново», токен агента
(необязательный: «Без бота»); дальше — команда подключения (gwjoin.py).

Над клиентом агента: устройства-кандидаты, номер следующего слота, бот слота и строки слотов для
диалогов — чтения модуля слотов (строка слота — из карточки, словарём прежней сборки:
bot/screens/slots), устройство — чтение модуля устройств; токен бота до кода — действие модуля слотов
`join_bot_put` вместе с ответом `getMe`, который спрашивает сам бот сервера своей сессией Bot API.
Telegram не ответил или не принял токен — токен всё равно записывается (кто этот бот, спросит такт),
как прежде; не похож на токен — переспрос."""

from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from awgbot.bot import texts
from awgbot.bot import ui
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import GwMarkCB
from awgbot.bot.errors import error_line, spoken
from awgbot.bot.states import GatewayToken
from awgbot.bot.handlers.common import call, edit, ask_here, cleanup_content, reask
from awgbot.bot.screens import slots as sc
from awgbot.proto.errors import ApiError

from ._router import router
from .gwjoin import gwjoin_go
from .gwtoken import _TOKEN_FORM, _TOKEN_MAX, NOT_A_TOKEN, TokenRefused, _getme


def _slot_of(callback_data) -> int:
    return int(getattr(callback_data, "slot", 0) or 0)


async def _device(agent, device_id: int):
    """Устройство по номеру из кнопки; нет его (или не своё) — `None`."""
    if not device_id:
        return None
    try:
        return await agent.devices.get(int(device_id))
    except ApiError as e:
        if e.name == "denied" or e.data.get("why") == "no_device":
            return None
        raise


async def _state(agent, slot: int) -> dict | None:
    """Строка слота словарём прежней сборки (`gateway`, `device`, `active` …); слота нет — `None`."""
    found = await sc.card(agent, slot)
    if found is None:
        return None
    row = next((r for r in found.rows if int(r.gateway.id) == int(slot)), None)
    return None if row is None else sc.row_state(row)


async def _peek(agent, slot: int) -> int:
    """Номер слота токена: слот замены или тот, что получит следующая команда («число слотов + 1» после
    снятия слота 1 при живом 2 давало токен не тому слоту)."""
    if slot:
        return slot
    got: int = await agent.slots.join_peek()
    return got


async def _has_token(agent, slot: int) -> bool:
    return bool((await agent.slots.bot(slot)).token)


@router.callback_query(GwMarkCB.filter(F.action == "pick_list"))
async def gateway_pick_list(cb: CallbackQuery, callback_data: GwMarkCB, agent):
    slot = _slot_of(callback_data)
    cands = await agent.slots.candidates()
    await cb.answer()
    if not cands:
        await edit(cb, texts.GATEWAY_PICK_EMPTY, kb.gateway_choose_kind(False, slot))
        return
    from awgbot.bot import paging
    await edit(cb, texts.GATEWAY_PICK_INTRO,
               kb.gateway_pick(cands, slot, page=paging.page_of(cb.message.chat.id, "gwpick", slot)))


@router.callback_query(GwMarkCB.filter(F.action == "pick"))
async def gateway_pick(cb: CallbackQuery, callback_data: GwMarkCB, agent):
    dev = await _device(agent, callback_data.device_id)
    if dev is None:
        await cb.answer(ui.Toast.no_device, show_alert=True)
        return
    await cb.answer()
    slot = _slot_of(callback_data)
    replace_state = await _state(agent, slot) if slot else None
    prev = replace_state.get("device") if replace_state else None
    standby = not slot and bool(await agent.slots.list())
    await edit(cb, texts.gateway_mark_ask(dev, prev, standby=standby, replace_state=replace_state),
               kb.gateway_mark_confirm(dev.id, slot))


@router.callback_query(GwMarkCB.filter(F.action == "mark_yes"))
async def gateway_mark_yes(cb: CallbackQuery, callback_data: GwMarkCB, agent, store, state: FSMContext):
    """Существующее устройство — та же дорога, что у нового: токен бота
    слота (если его ещё нет), затем команда подключения."""
    slot = _slot_of(callback_data)
    try:
        token_slot = await _peek(agent, slot)
    except ApiError as e:                          # слоты заняты, нет портов/подсетей
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        await state.clear()
        return
    if not await _has_token(agent, token_slot):
        await cb.answer()
        await state.set_state(GatewayToken.value)
        await state.update_data(gw_device_id=callback_data.device_id, gw_slot=slot)
        dev = await _device(agent, callback_data.device_id)
        name = dev.name if dev is not None else texts.gateway_new_name(token_slot)
        await ask_here(cb, store, state, texts.gateway_ask_token(name), "set_rt_gw", slot or 0,
                       markup=kb.gateway_join_token_input(callback_data.device_id, slot))
        return
    if not _first_press(cb):
        await cb.answer(ui.toast(JOIN_PREPARING), show_alert=True)   # двойное нажатие — одна команда
        return
    await cb.answer()
    await _screen_done(cb, store)
    await _gateway_setup_go(cb.message, agent, callback_data.device_id, slot)


@router.callback_query(GwMarkCB.filter(F.action == "new_ask"))
async def gateway_new_ask(cb: CallbackQuery, callback_data: GwMarkCB, agent, store, state: FSMContext):
    """Новый слот — сразу к выпуску, без подтверждения; замена машины —
    с подтверждением: прежняя потеряет линк."""
    slot = _slot_of(callback_data)
    if not slot:
        await gateway_new_yes(cb, callback_data, agent, store, state)
        return
    await cb.answer()
    st = await _state(agent, slot)
    prev = st.get("device") if st else None
    await edit(cb, texts.gateway_new_ask(slot, prev_name=prev.name if prev else "",
                                         active=bool(st and st.get("active"))),
               kb.gateway_new_confirm(slot))


@router.callback_query(GwMarkCB.filter(F.action == "new_yes"))
async def gateway_new_yes(cb: CallbackQuery, callback_data: GwMarkCB, agent, store, state: FSMContext):
    """Новая машина. Токен её бота спрашиваем ЗДЕСЬ и один раз на слот: он
    уедет шлюзу каналом после кода, и установка на шлюзе не задаст ни одного
    вопроса. Токен уже есть — идём сразу к команде."""
    slot = _slot_of(callback_data)
    try:
        token_slot = await _peek(agent, slot)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        await state.clear()
        return
    if not await _has_token(agent, token_slot):
        await cb.answer()
        await state.set_state(GatewayToken.value)
        await state.update_data(gw_slot=slot)
        await ask_here(cb, store, state, texts.gateway_ask_token(texts.gateway_new_name(token_slot)),
                       "set_rt_gw", slot or 0, markup=kb.gateway_join_token_input(0, slot))
        return
    if not _first_press(cb):
        await cb.answer(ui.toast(JOIN_PREPARING), show_alert=True)   # двойное нажатие — одна команда
        return
    await cb.answer()
    await _screen_done(cb, store)
    await _gateway_setup_go(cb.message, agent, slot=slot)


@router.callback_query(GwMarkCB.filter(F.action == "same"))
async def gateway_same_ask(cb: CallbackQuery, callback_data: GwMarkCB, agent):
    """«🔁 Настроить заново» — то же устройство слота, новая команда."""
    slot = _slot_of(callback_data)
    st = await _state(agent, slot) if slot else None
    if st is None:
        await cb.answer(ui.toast("Такого шлюза нет"), show_alert=True)
        return
    await cb.answer()
    await edit(cb, texts.gateway_same_ask(st), kb.gateway_same_confirm(slot))


@router.callback_query(GwMarkCB.filter(F.action == "same_yes"))
async def gateway_same_yes(cb: CallbackQuery, callback_data: GwMarkCB, agent, store):
    if not _first_press(cb):
        await cb.answer(ui.toast(JOIN_PREPARING), show_alert=True)   # двойное нажатие — одна команда
        return
    await cb.answer()
    await _screen_done(cb, store)
    slot = _slot_of(callback_data)
    # решение «без бота» у слота остаётся в силе и при новой команде тому же устройству: бота не обещаем
    no_bot = bool(slot and (await agent.slots.bot(slot)).off)
    await gwjoin_go(cb.message, agent, slot=slot, same=True, no_bot=no_bot)


@router.callback_query(GwMarkCB.filter(F.action == "no_bot"))
async def gateway_no_bot(cb: CallbackQuery, callback_data: GwMarkCB, agent, store, state: FSMContext):
    """«Без бота» под приглашением к токену: ввод токена закрыт, команда
    подключения — сразу, как после токена; решение «без бота» едет с заявкой
    и пишется слоту верным кодом. Устройство и слот — из кнопки (данные
    диалога могли уйти с навигацией). Кнопка действует, пока приглашение в
    силе: ввод токена ещё открыт и токена у слота по-прежнему нет. Приглашение
    могло остаться в чате после принятого токена (старое сообщение Telegram не
    удаляет) — нажатие на нём выпустило бы вторую команду, а верный код по ней
    снял бы с сервера только что введённый токен."""
    slot = _slot_of(callback_data)
    live = await state.get_state() == GatewayToken.value.state
    if live:
        try:
            live = not await _has_token(agent, await _peek(agent, slot))
        except ApiError as e:
            if not spoken(e):
                raise
            live = False
    if not live:
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    if not _first_press(cb):
        await cb.answer(ui.toast(JOIN_PREPARING), show_alert=True)   # двойное нажатие — одна команда
        return
    await state.clear()
    await cb.answer()
    await _screen_done(cb, store)
    await gwjoin_go(cb.message, agent, device_id=callback_data.device_id or None, slot=slot, no_bot=True)


@router.message(GatewayToken.value)
async def gateway_token_received(message: Message, state: FSMContext, agent, store):
    token = (message.text or "").strip()
    try:
        await message.delete()          # токен в истории чата не держим — и
    except Exception:                   # noqa: BLE001
        pass                            # непринятый тоже: секрет есть секрет
    data = await state.get_data()
    slot = int(data.get("gw_slot") or 0)
    try:
        token_slot = await _peek(agent, slot)
    except ApiError as e:
        if not spoken(e):
            raise
        await state.clear()
        await reask(message, store, state, error_line(e))
        return
    if not _TOKEN_FORM.fullmatch(token) or len(token) > _TOKEN_MAX:
        # не токен — агенту строка не уходит (и длиннее поля договора не уйдёт): прежние слова отказа записи
        await reask(message, store, state, f"⚠️ {NOT_A_TOKEN}")
        return
    # кто этот бот — сразу: карточка слота ведёт в его чат ссылкой; Telegram не ответил или не
    # принял токен — токен всё равно записывается, кто этот бот, спросит такт
    try:
        me = await _getme(token)
    except TokenRefused:
        me = None
    try:
        await agent.slots.join_bot_put(token_slot, token, me)
    except ApiError as e:
        if not spoken(e):
            raise
        await reask(message, store, state, error_line(e))
        return
    await state.clear()
    await cleanup_content(message.bot, store, message.chat.id)   # приглашение отслужило
    # Токен спрашивают из двух мест: «новая машина» и замена машины со сменой
    # ключей. Куда возвращаться, помнит state.
    device_id = data.get("gw_device_id")
    if device_id:
        await _gateway_setup_go(message, agent, int(device_id), slot)
        return
    await _gateway_setup_go(message, agent, slot=slot)


JOIN_PREPARING = "Команда подключения уже готовится — она придёт следующим сообщением"
_PRESSED: dict[tuple[int, int], float] = {}


def _first_press(cb: CallbackQuery) -> bool:
    """Первое нажатие «Подключить / Заменить / Настроить заново» под этим
    сообщением: второе, пришедшее раньше, чем экран сменился, —
    вторая команда и второй слот. Помним минуту."""
    import time
    now = time.monotonic()
    for k, at in list(_PRESSED.items()):
        if now - at > 60:
            _PRESSED.pop(k, None)
    key = (cb.message.chat.id, cb.message.message_id)
    if key in _PRESSED:
        return False
    _PRESSED[key] = now
    return True


async def _screen_done(cb: CallbackQuery, store) -> None:
    """Экран выбора отслужил: команду несёт отдельное сообщение подключения."""
    await edit(cb, "🛰 Готовлю команду подключения…", None)
    await call(store.add_content_msg_id, cb.message.chat.id, cb.message.message_id)


async def _gateway_setup_go(message: Message, agent, device_id: int | None = None,
                            slot: int = 0) -> None:
    """Своё устройство (device_id) или новое «Шлюз N»; новый слот (slot 0)
    или замена в слоте — команда подключения и сообщение подключения."""
    await gwjoin_go(message, agent, device_id=device_id, slot=slot)
