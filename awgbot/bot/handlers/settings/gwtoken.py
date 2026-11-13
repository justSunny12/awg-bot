"""gwtoken.py — «🤖 Токен бота» в «⚙️ Настройки → 🔧 Сервис»: выбор шлюза, ввод нового токена (прежнего или нового бота), отправка шлюзу каналом; «🚫 Убрать бота шлюза».

Смена аварийная (токен утёк и отозван в BotFather): бот шлюза на мёртвом
токене сам ничего не примет, поэтому кнопка — на сервере, а на шлюз токен
везёт канал конфигурации (раздел token документа конфигурации). На экранах
шлюза и в агенте кнопок нет. Регистрируется раньше общего do (actions).

Шлюз может жить и без бота: «🚫 Убрать бота шлюза» — рядом с вводом токена,
только у шлюза новой формы канала (шлюз прежнего выпуска раздела «без бота»
не поймёт); токен уходит с сервера, вернуть бота — ввести токен снова.

Над клиентом агента: шлюзы и их бот — чтения модуля слотов (`token_slots`, `bot`), запись токена
и «без бота» — его действия от telegram:<номер> под ключом события; документ шлюзу уходит из тела
операции, ответ говорит, на связи ли шлюз. Жив ли новый токен и чей это бот, спрашивает сам бот
сервера — `getMe` своей сессией Bot API (короткие сроки, повтор соединения): ответ уходит агенту
вместе с токеном, агент по нему сверяет бота и запоминает, кто он. Раздел «🔧 Сервис» с итогом
рисуют общие разделы над сервисами — мостом (slotbridge)."""
from __future__ import annotations

import re

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.slots.acts.model import BotMe
from awgbot.agent.slots.model import BotToken
from awgbot.bot import keyboards as kb
from awgbot.bot import texts, ui
from awgbot.bot.agent.refusal import op_of
from awgbot.bot.callbacks import SetCB
from awgbot.bot.errors import spoken
from awgbot.bot.handlers.common import ask_here, call, edit, edit_nav, reask
from awgbot.bot.screens import bridge, with_note
from awgbot.bot.states import GatewayBotToken
from awgbot.bot.texts import refusals
from awgbot.bot.texts.routing import dialogs as td
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Max

from . import slotbridge
from ._router import router

ROLE = "admin"
# длина токена — в пределах договора: длиннее строка не уйдёт агенту, а для человека это «не токен»
_TOKEN_MAX = next(m.n for m in getattr(BotToken, "__metadata__", ()) if isinstance(m, Max))
_TOKEN_FORM = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")
NOT_A_TOKEN = "это не похоже на токен бота — жду строку вида 123456789:AA…"
TG_REFUSED = "Telegram не принял этот токен"
TG_SILENT = "Telegram не ответил на проверку"


class TokenRefused(Exception):
    """Токен не прошёл проверку бота (форма или ответ Telegram); слова — в самом исключении."""


async def _names(agent) -> dict[int, str]:
    """Шлюзы, которым токен довезёт канал: слот → «имя (подпись)»."""
    return {int(s.slot): s.name for s in await agent.slots.token_slots()}


@router.callback_query(SetCB.filter((F.sec == "gtk") & (F.act == "do")))
async def gwtoken_action(cb: CallbackQuery, callback_data: SetCB, agent, store, state: FSMContext):
    """pick — выбор шлюза (один — сразу приглашение к вводу); ask — приглашение по слоту;
    off_ask — диалог «🚫 Убрать бота шлюза», off — убрать."""
    key = callback_data.key
    if key == "pick":
        slots = list((await _names(agent)).items())
        if not slots:
            await cb.answer(ui.toast("Отправить токен по каналу конфигурации некому: нужен агент шлюза v3.3.0"), show_alert=True)
            return
        if len(slots) > 1:
            await edit(cb, texts.GATEWAY_TOKEN_PICK, kb.gateway_token_pick(slots))
            await cb.answer()
            return
        await _ask(cb, agent, store, state, *slots[0])
        return
    if key == "ask":
        try:
            slot = int(callback_data.val or 0)
        except ValueError:
            slot = 0
        names = await _names(agent)
        if slot in names:
            await _ask(cb, agent, store, state, slot, names[slot])
            return
    if key in ("off_ask", "off"):
        await _off(cb, agent, store, state, key, callback_data.val)
        return
    await cb.answer(ui.Toast.stale, show_alert=True)


async def _ask(cb: CallbackQuery, agent, store, state: FSMContext, slot: int, name: str) -> None:
    """Приглашение к вводу токена; у шлюза новой формы с ботом — и «🚫 Убрать бота шлюза»."""
    bot = await agent.slots.bot(slot)
    await cb.answer()
    await state.set_state(GatewayBotToken.value)
    await state.update_data(gw_slot=slot, gw_name=name, gw_no_bot=bot.no_bot)
    await ask_here(cb, store, state, texts.gateway_token_prompt(name, bot.no_bot), "set_svc", 0,
                   markup=kb.gateway_token_input(slot) if bot.removable else None)


async def _off(cb: CallbackQuery, agent, store, state: FSMContext, key: str, val: str) -> None:
    """off_ask — диалог на месте приглашения (ввод токена закрыт); off — токен
    прочь с сервера, решение «без бота» шлюзу документом, «🔧 Сервис» с итогом.
    Слот снят, шлюз ушёл на прежнюю форму или бот уже убран — кнопка устарела."""
    try:
        slot = int(val or 0)
    except ValueError:
        slot = 0
    names = await _names(agent)
    if slot not in names or not (await agent.slots.bot(slot)).removable:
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
        await call(store.remove_content_msg_id, cb.message.chat.id, cb.message.message_id)
        await cb.answer()
        return
    try:
        online = await agent.slots.bot_off(slot)
    except ApiError as e:
        if not spoken(e):
            raise
        await cb.answer(ui.toast(e), show_alert=True)
        return
    text, markup = await slotbridge.svc_screen()
    await edit_nav(cb, store, with_note(text, td.gateway_bot_off_done(names[slot], online)), markup)
    await cb.answer()


def _said(e: ApiError) -> str:
    """Слова отказа агента как есть (без разметки и обрезки) — так прежде шёл текст исключения."""
    found = refusals.said(e.name, e.data, op_of(e))
    return found.text if found is not None else ""


@router.message(GatewayBotToken.value)
async def gwtoken_received(message: Message, state: FSMContext, agent, store):
    """Новый токен: сообщение сразу прочь (секрет), getMe новым токеном (токен
    живой) — ботом сервера; бот не сервера и не другого шлюза — агент пишет
    токен в env ВПС, шлюзу — каналом документом, сейчас или при подключении.
    Бот новый — напомнить нажать у него «Старт». Ошибка — переспрос, ввод
    остаётся."""
    token = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:                                     # noqa: BLE001
        pass
    data = await state.get_data()
    slot = int(data.get("gw_slot") or 0)
    try:
        me = await _getme(token)
    except TokenRefused as e:
        await reask(message, store, state, texts.gateway_token_refused(str(e)))
        return
    if await state.get_state() != GatewayBotToken.value.state:
        return                                            # «✖️ Отмена», пока ждали Telegram, — не записываем
    try:
        got = await agent.slots.bot_put(slot, token, me)
    except ApiError as e:
        if not spoken(e):
            raise
        await reask(message, store, state, texts.gateway_token_refused(_said(e)))
        return
    await state.clear()
    sent = td.GATEWAY_TOKEN_SENT_NEW if data.get("gw_no_bot") else texts.GATEWAY_TOKEN_SENT
    note = sent if got.online else texts.GATEWAY_TOKEN_QUEUED
    if got.new_bot:
        note += "\n" + texts.gateway_token_new_bot(me.username)
    await bridge.back_to_context(message, store, data, ROLE, note=note)


async def _getme(token: str) -> BotMe:
    """getMe новым токеном сессией бота сервера: номер, короткое имя и имя профиля бота. Не похоже
    на токен, Telegram не принял или не ответил — `TokenRefused`."""
    if not _TOKEN_FORM.fullmatch(token) or len(token) > _TOKEN_MAX:
        raise TokenRefused(NOT_A_TOKEN)
    from aiogram import Bot
    from aiogram.exceptions import TelegramUnauthorizedError
    from awgbot.bot.tg import session as tgsession
    bot = Bot(token, session=tgsession.make())
    try:
        me = await bot.get_me()
    except TelegramUnauthorizedError:
        raise TokenRefused(TG_REFUSED) from None
    except Exception:                                     # noqa: BLE001 — текст ошибки aiohttp несёт URL с токеном
        raise TokenRefused(TG_SILENT) from None
    finally:
        try:
            await bot.session.close()
        except Exception:                                 # noqa: BLE001
            pass
    username = str(me.username or "")
    return BotMe(id=int(me.id), username=username[:64], name=str(getattr(me, "first_name", "") or username)[:64])
