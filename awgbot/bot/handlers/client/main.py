"""main.py — часть пакета client (см. __init__): роутер, /start и команды с кодом (они стоят раньше
обработчиков ввода; код предъявляет агент — codes.py) и сборка главной прежним слоем: её зовут
удаление устройства, ссылки на экраны и реестр экранов вне события. Главная над агентом — home.py и
bot/screens/home.py."""
from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from awgbot.bot import keyboards as kb
from awgbot.bot import links, texts
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers.common import (
    call, cleanup_content, edit_nav, purge_menus, send_menu, show_screen)


router = Router(name="client")
router.message.filter(RoleFilter("client", "activation"))
router.callback_query.filter(RoleFilter("client"))

ADD_FROM_DEVICES = kb.ADD_FROM_DEVICES   # «➕ Устройство» из списка устройств


def _bot_username(services) -> str:
    return getattr(services, "bot_username", "") or ""


# ── главная ──────────────────────────────────────────────────────────────────

async def main_payload(services, client):
    """(текст, клавиатура) главной пользователя."""
    server_ok = await call(services.server_ok_cached)     # 0 exec: статус из state
    slots = await call(services.device_quota, client.id)
    routing_ok = await call(services.routing_health_for_client, client)
    held = await call(services.db.list_held_devices, client.id)
    traffic = await call(services.db.get_client_traffic, client.id)
    routing_visible = await call(services.routing_client_visible, client)
    routing_on = await call(services.routing_profile_on, client.id) if routing_visible else False
    text = texts.greeting_client(client, server_ok, slots, routing_ok, held=held, traffic=traffic,
                                 routing_on=routing_on, bot_username=_bot_username(services))
    used, limit = slots
    markup = kb.client_main(has_devices=used > 0 or bool(held), routing_visible=routing_visible,
                            client_id=client.id, can_add=not limit or used < limit)
    return text, markup


async def _show_main(target, services, client, *, via_edit=None):
    """Главная одним заходом. Держит инвариант «одно активное меню»: новое
    гасит прежнее. Стирает промежуточные служебные сообщения диалога."""
    text, markup = await main_payload(services, client)
    if via_edit is not None:
        await cleanup_content(via_edit.bot, services, via_edit.message.chat.id,
                              keep=via_edit.message.message_id)      # финишер становится главной
        await edit_nav(via_edit, services, text, markup)
    else:
        await cleanup_content(target.bot, services, target.chat.id)
        await send_menu(target, services, text, markup)


# ── /start и активация ───────────────────────────────────────────────────────

@router.message(CommandStart(deep_link=True), RoleFilter("activation"))
async def start_activation(message: Message, command: CommandObject, services, agent, store, state: FSMContext):
    """Переход по ссылке-инвайту /start {код}; ссылка на список — не код:
    незнакомцу — как холодный старт."""
    from awgbot.util import listlink
    await state.clear()
    code = (command.args or "").strip()
    if listlink.is_list(code):
        await message.answer(texts.COLD_START_GREETING)
        return
    await _try_activate(message, services, code, agent, store)


@router.message(CommandStart(), RoleFilter("activation"))
async def start_cold(message: Message, state: FSMContext):
    """Холодный старт: незнакомец нажал «Запустить» без кода-инвайта."""
    await state.clear()
    await message.answer(texts.COLD_START_GREETING)


@router.message(Command("code"), RoleFilter("activation"))
async def code_activation(message: Message, command: CommandObject, services, agent, store, state: FSMContext):
    await state.clear()
    code = (command.args or "").strip()
    if not code:
        await message.answer(texts.CODE_NO_ARG)
        return
    await _try_activate(message, services, code, agent, store)


async def _try_activate(message: Message, services, code: str, agent, store):
    """Код от незнакомца — по виду: код администратора, код передачи устройства (F…), иначе
    приглашение. Предъявляет агент (handlers/client/codes.py)."""
    from . import codes
    code = code.strip()
    if getattr(services, "admin_code_shaped", lambda _t: False)(code):
        # код администратора, присланный командой /code или ссылкой /start: тот же путь, что сообщением
        from awgbot.bot.handlers import admincode
        await admincode.claim(message, services, agent, code, stranger=True)
        return
    if code[:1] == "F":
        await codes.holder_stranger(message, agent, store, code)
        return
    await codes.profile_stranger(message, agent, store, code)


async def take_code_as_member(message: Message, agent, store, code: str) -> None:
    """Код от того, у кого уже есть профиль — гость или пользователь.

    F… — ещё одно устройство от того же владельца (иной владелец — отказ, код
    цел). C… — у пользователя отказ «уже есть доступ»; у гостя — переход во
    владельцы с переносом всех переданных устройств. Предъявляет агент
    (handlers/client/codes.py).
    """
    from . import codes
    code = code.strip()
    if code[:1] == "F":
        await codes.holder_member(message, agent, store, code)
        return
    await codes.profile_member(message, agent, store, code)


# грамматика ссылок — bot/links.py (её знает и уведомитель: метка «-n»); имя
# здесь — для пакета handlers.client и тестов, обработчики зовут links напрямую
parse_link = links.parse_client


@router.message(CommandStart(deep_link=True), RoleFilter("client"))
async def start_client_with_code(message: Message, command: CommandObject, client, services, agent, store,
                                 state: FSMContext):
    """/start {payload} у действующего пользователя: ссылка на экран (подписка,
    РФ-доступ, устройство) или чужое устройство ему в держание."""
    await state.clear()
    payload = (command.args or "").strip()
    if await open_list_link(message, services, "client", client, payload):
        return
    bare, new = links.strip_new(payload)
    link = links.parse_client(bare)
    if link is not None:
        if not await show_screen(message, services, "client", client, *link, new=new):
            await _show_main(message, services, client)
        return
    await take_code_as_member(message, agent, store, payload)     # код — по исходному параметру


async def open_list_link(message: Message, services, role: str, client, payload: str) -> bool:
    """«list-…» у пользователя и гостя — раньше кода приглашения: свой вид открыть,
    чужой — главная роли (без слова о том, что список существует)."""
    from awgbot.bot import lists
    from awgbot.util import listlink
    lst = listlink.parse(payload)
    if lst is None:
        return False
    if not await lists.open_link(message, services, role, client, lst):   # команду open_link уже убрал
        from awgbot.bot.handlers.common import show_main_menu
        await show_main_menu(message, services, role, client)
    return True


@router.message(Command("code"), RoleFilter("client"))
async def code_client(message: Message, command: CommandObject, agent, store, state: FSMContext):
    await state.clear()
    code = (command.args or "").strip()
    if not code:
        await message.answer(texts.CODE_NO_ARG)
        return
    await take_code_as_member(message, agent, store, code)


@router.message(CommandStart(), RoleFilter("client"))
async def start_client(message: Message, agent, who, store, state: FSMContext):
    """/start без параметра — главная над агентом. Обработчик остаётся здесь: он должен стоять
    раньше обработчиков ввода (/start посреди диалога — «начать заново»), а части пакета
    регистрируются после этого модуля."""
    from .home import show_main
    await state.clear()
    await purge_menus(message.bot, store, message.chat.id)   # /start = заново
    await show_main(message, agent, who, store)
