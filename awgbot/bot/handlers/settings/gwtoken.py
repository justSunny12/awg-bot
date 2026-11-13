"""gwtoken.py — «🤖 Токен бота» в «⚙️ Настройки → 🔧 Сервис»: выбор шлюза, ввод нового токена (прежнего или нового бота), отправка шлюзу каналом; «🚫 Убрать бота шлюза».

Смена аварийная (токен утёк и отозван в BotFather): бот шлюза на мёртвом
токене сам ничего не примет, поэтому кнопка — на сервере, а на шлюз токен
везёт канал конфигурации (раздел token документа конфигурации). На экранах
шлюза и в агенте кнопок нет. Регистрируется раньше общего do (actions).

Шлюз может жить и без бота: «🚫 Убрать бота шлюза» — рядом с вводом токена,
только у шлюза новой формы канала (шлюз прежнего выпуска раздела «без бота»
не поймёт); токен уходит с сервера, вернуть бота — ввести токен снова."""
from __future__ import annotations

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import store
from awgbot.bot import gwbot, sections
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.common import ask_here, back_to_context, call, edit, reask
from awgbot.bot.roles import MAIN
from awgbot.bot.texts.routing import dialogs as td
from awgbot.bot.states import GatewayBotToken
from awgbot.domain.services.types import ServiceError

from ._router import router


@router.callback_query(SetCB.filter((F.sec == "gtk") & (F.act == "do")))
async def gwtoken_action(cb: CallbackQuery, callback_data: SetCB, services, state: FSMContext):
    """pick — выбор шлюза (один — сразу приглашение к вводу); ask — приглашение по слоту;
    off_ask — диалог «🚫 Убрать бота шлюза», off — убрать."""
    key = callback_data.key
    if key == "pick":
        slots = await call(services.gateway_token_slots)
        if not slots:
            await cb.answer(ui.toast("Отправить токен по каналу конфигурации некому: нужен агент шлюза v3.3.0"), show_alert=True)
            return
        if len(slots) > 1:
            await edit(cb, texts.GATEWAY_TOKEN_PICK, kb.gateway_token_pick(slots))
            await cb.answer()
            return
        await _ask(cb, services, state, *slots[0])
        return
    if key == "ask":
        try:
            slot = int(callback_data.val or 0)
        except ValueError:
            slot = 0
        names = dict(await call(services.gateway_token_slots))
        if slot in names:
            await _ask(cb, services, state, slot, names[slot])
            return
    if key in ("off_ask", "off"):
        await _off(cb, services, state, key, callback_data.val)
        return
    await cb.answer(ui.Toast.stale, show_alert=True)


async def _ask(cb: CallbackQuery, services, state: FSMContext, slot: int, name: str) -> None:
    """Приглашение к вводу токена; у шлюза новой формы с ботом — и «🚫 Убрать бота шлюза»."""
    removable = await gwbot.removable(services, slot)
    await cb.answer()
    await state.set_state(GatewayBotToken.value)
    no_bot = await gwbot.no_bot(services, slot)
    await state.update_data(gw_slot=slot, gw_name=name, gw_no_bot=no_bot)
    await ask_here(cb, services, state, texts.gateway_token_prompt(name, no_bot), "set_svc", 0,
                   markup=kb.gateway_token_input(slot) if removable else None)


async def _off(cb: CallbackQuery, services, state: FSMContext, key: str, val: str) -> None:
    """off_ask — диалог на месте приглашения (ввод токена закрыт); off — токен
    прочь с сервера, решение «без бота» шлюзу документом, «🔧 Сервис» с итогом.
    Слот снят, шлюз ушёл на прежнюю форму или бот уже убран — кнопка устарела."""
    try:
        slot = int(val or 0)
    except ValueError:
        slot = 0
    names = dict(await call(services.gateway_token_slots))
    if slot not in names or not await gwbot.removable(services, slot):
        await cb.answer(ui.Toast.stale, show_alert=True)
        return
    if key == "off_ask":
        # кнопка — часть приглашения к токену этого слота: ввод закрыт (новый токен уже принят, ушли
        # в другой раздел) — приглашение отслужило, а сообщение могло остаться в чате
        asked = await state.get_state() == GatewayBotToken.value.state \
            and int((await state.get_data()).get("gw_slot") or 0) == slot
        if not asked:
            await cb.answer(ui.Toast.stale, show_alert=True)
            return
        await state.clear()
        await edit(cb, td.gateway_bot_off_ask(names[slot]), kb.gateway_bot_off_confirm(slot))
        # приглашение стало диалогом: из служебных долой, иначе уборка снесёт его вместе с меню
        await call(store.of(services).remove_content_msg_id, cb.message.chat.id, cb.message.message_id)
        await cb.answer()
        return
    try:
        await call(services.gateway_bot_off, slot)
    except ServiceError as e:
        await cb.answer(ui.toast(e), show_alert=True)
        return
    from awgbot.runtime import linkserver
    srv = linkserver.current()
    online = bool(srv is not None and srv.online(slot))
    if srv is not None:
        srv.deliver_soon()                                # документ «без бота» — без ожидания такта
    await sections.render(cb, MAIN, services, "svc", note=td.gateway_bot_off_done(names[slot], online))
    await cb.answer()


@router.message(GatewayBotToken.value)
async def gwtoken_received(message: Message, state: FSMContext, services):
    """Новый токен: сообщение сразу прочь (секрет), getMe новым токеном с ВПС
    (токен живой), бот не сервера и не другого шлюза — запись в env ВПС;
    шлюзу — каналом документом, сейчас или при подключении. Бот новый —
    напомнить нажать у него «Старт». Ошибка — переспрос, ввод остаётся."""
    token = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:                                     # noqa: BLE001
        pass
    data = await state.get_data()
    slot = int(data.get("gw_slot") or 0)
    try:
        bot_id, username = await _getme(token)
        check = await call(services.gateway_token_check, slot, token, bot_id, username)
        if await state.get_state() != GatewayBotToken.value.state:
            return                                        # «✖️ Отмена», пока ждали Telegram, — не записываем
        await call(services.gateway_token_replace, slot, token)
    except ServiceError as e:
        await reask(message, services, state, texts.gateway_token_refused(str(e)))
        return
    await state.clear()
    from awgbot.runtime import gwbotme, linkserver
    await gwbotme.refresh(services, slot)
    srv = linkserver.current()
    online = bool(srv is not None and srv.online(slot))
    if srv is not None:
        srv.deliver_soon()                                # документ с новым токеном — без ожидания такта
    sent = td.GATEWAY_TOKEN_SENT_NEW if data.get("gw_no_bot") else texts.GATEWAY_TOKEN_SENT
    note = sent if online else texts.GATEWAY_TOKEN_QUEUED
    if check.get("new_bot"):
        note += "\n" + texts.gateway_token_new_bot(check.get("username") or "")
    await back_to_context(message, services, data, "admin", note=note)


async def _getme(token: str) -> tuple[int, str]:
    """getMe новым токеном с ВПС: (id, username). Не похоже на токен, Telegram
    не принял или не ответил — ServiceError."""
    import re
    if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", token):
        raise ServiceError("это не похоже на токен бота — жду строку вида 123456789:AA…")
    from aiogram import Bot
    from aiogram.exceptions import TelegramUnauthorizedError
    from awgbot.bot.tg import session as tgsession
    bot = Bot(token, session=tgsession.make())
    try:
        me = await bot.get_me()
    except TelegramUnauthorizedError:
        raise ServiceError("Telegram не принял этот токен") from None
    except Exception:                                     # noqa: BLE001 — текст ошибки aiohttp несёт URL с токеном
        raise ServiceError("Telegram не ответил на проверку") from None
    finally:
        try:
            await bot.session.close()
        except Exception:                                 # noqa: BLE001
            pass
    return int(me.id), str(me.username or "")
