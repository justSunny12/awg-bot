"""home.py — `/start`, `/code` и главная роли: одна точка входа в меню.

Главная — по слову маршрута входа (`admin`, `client`, `invited`; у установки шлюза — `gateway`): таблица
`MAINS` держит сборщик главной на слово, строку дописывает раздел роли. Слова без строки главной не получают:
`/start` им — тишина, устаревшая кнопка только гаснет. Сборщик — `async main(**ctx) -> (текст, клавиатура) |
None`; `ctx` — данные обновления (`who`, `role`, `clock`, `db`, `link`, `br`, …) и `chat_id`. Он же — вид `main`
реестра экранов: туда возвращается ввод, у которого экрана-контекста нет.

`/start` знакомого — «начать заново»: память диалога, все прошлые меню и служебные сообщения прочь, главная
новым сообщением; параметр ссылки, которого никто не разобрал, ведёт туда же. Ссылка на список (`list-…`) — экран
вида на месте живого меню, если вид у роли есть; `refresh` администратора сервера («обновлено … 🔄») — замер сейчас
и главная на месте живого меню, у шлюза — замер монитора и панель так же; команда в обоих случаях убирается
из чата. Ссылка на экран администратора сервера (`cl-<n>`, с меткой «-n» из уведомления — новым сообщением
внизу) — экран вида реестра на месте живого меню; экрана нет — служебное убрано и главная новым меню, история меню
цела. Ветка общая для всех видов: разделы только регистрируют вид. Незнакомцу (слово
`activation`) — только активация: без кода и по ссылке на список — приветствие холодного старта, с кодом —
предъявление (`identity.claim`). Принятый код приглашения в профиль или код передачи устройства — приветствие
с выбором устройства (первым делом человеку нужна настройка, а не меню); код другого назначения — главная по
новому ответу агента: роль только что сменилась, прежний ответ входа устарел.

«🔄 Обновить» прежних сообщений администратора сервера (`Menu(refresh)`) и шлюза (`GwCB(refresh)`) — замер и
главная правкой сообщения под кнопкой; «⬅️ В меню» бота шлюза (`GwCB(panel)`) — как `Menu(main)`. «⬅️ В меню» (`Menu(main)`) знакомого и выход держателя на его главную (`FriendCB(refresh)`, в том числе
«✅ Настрою сам» после активации) — главная правкой сообщения под кнопкой, диалог сброшен; у слова без главной
нажатие идёт дальше — к устаревшей кнопке. Под выданным QR или файлом (служебное без текста — главной ему не стать)
выход удаляет это сообщение вместе с прочим служебным, и главная приходит новым: ключ в чате не остаётся.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Final, get_args

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.access import api as access_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Code
from awgbot.bot import links as screen_links
from awgbot.bot import lists, roles, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import FriendCB, GwCB, Menu
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers import friend
from awgbot.bot.handlers.admin import panel as admin_panel
from awgbot.bot.handlers.client import main as client_main
from awgbot.bot.handlers.gateway import panel as gateway_panel
from awgbot.bot.keyboards import client as client_kb
from awgbot.bot.middleware import ACTIVATION, ADMIN, CLIENT, INVITED, Gate, route
from awgbot.bot.roles import GATEWAY
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Max, Min
from awgbot.render import links
from awgbot.render.panel import holder as holder_words
from awgbot.render.panel import start as words

Main = Callable[..., Awaitable[screens.Parts | None]]

GATEWAY_MAIN: Final = "gateway"          # ключ главной установки шлюза: панель хоста, а не меню сервера
KNOWN: Final = (ADMIN, CLIENT, INVITED)   # слова маршрута знакомого
LABEL_MAX: Final = 128                    # подпись и короткое имя — как у отметки «написал» входа
HANDLE_MAX: Final = 64

# слово → сборщик главной; строки дописывают разделы ролей
MAINS: dict[str, Main] = {ADMIN: admin_panel.render, CLIENT: client_main.render, INVITED: friend.render,
                          GATEWAY_MAIN: gateway_panel.render}
# слово главной → замер по ссылке «обновлено … 🔄»
_REFRESH: dict[str, Callable[[Link], Awaitable[None]]] = {ADMIN: admin_panel.refresh, GATEWAY_MAIN: gateway_panel.refresh}

# пределы длины кода — из договора: код не по форме агенту не уходит (провод отверг бы его до операции)
_CODE_MIN: Final = next(a.n for a in get_args(Code) if isinstance(a, Min))
_CODE_MAX: Final = next(a.n for a in get_args(Code) if isinstance(a, Max))


def _key(ctx: dict[str, Any]) -> str:
    """Ключ главной: на установке шлюза у знакомого одна главная — панель шлюза; иначе — слово маршрута."""
    word = str(ctx.get("role") or "")
    if ctx.get("br") is GATEWAY and word in KNOWN:
        return GATEWAY_MAIN
    return word


def main_of(ctx: dict[str, Any]) -> Main | None:
    """Сборщик главной для данных обновления; `None` — у слова главной нет."""
    return MAINS.get(_key(ctx))


async def render_main(**ctx: Any) -> screens.Parts | None:
    found = main_of(ctx)
    return None if found is None else await found(**ctx)


async def _main_screen(ref: int, **ctx: Any) -> screens.Parts | None:
    return await render_main(**ctx)


screens.register("main", _main_screen)


async def show_main(bot: Bot, chat: int, /, **data: Any) -> None:
    """Главная роли новым сообщением в чат (прежнее живое меню гаснет). `data` — данные обновления как есть
    (служебные имена снимает `screens.context`); у слова без главной — ничего."""
    parts = await render_main(**screens.context(data, chat_id=chat))
    if parts is None:
        return
    db: Db = data["db"]
    await show.send_menu_to(bot, db, chat, *parts)


def _bot_of(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    return message.bot


async def _open(message: Message, payload: str, db: Db, data: dict[str, Any]) -> bool:
    """Ссылка, у которой есть свой экран: список — вид роли; `refresh` администратора сервера и шлюза — замер и
    главная на месте живого меню. `False` — ссылку никто не разобрал."""
    listed = links.parse(payload)
    if listed is not None:
        return await lists.open_link(message, db, listed, **data)
    if _key(data) == ADMIN and payload != links.REFRESH:
        bare, new = screen_links.strip_new(payload)
        screen = screen_links.parse_admin(bare)
        if screen is None:
            return False
        if await show.show_screen(message, db, *screen, new=new, **data):
            return True
        # ссылка своя, а экрана нет: команда уже убрана, служебное — тоже, главная новым меню (прежнее гаснет);
        # история меню остаётся — стирает её только «начать заново»
        bot = _bot_of(message)
        await show.cleanup_content(bot, db, message.chat.id)
        await show_main(bot, message.chat.id, db=db, **data)
        return True
    measure = _REFRESH.get(_key(data))
    if payload != links.REFRESH or measure is None:
        return False
    await measure(data["link"])
    parts = await render_main(**screens.context(data, chat_id=message.chat.id, db=db))
    if parts is None:
        return False
    await show.forget_secret(message)
    await show.show_parts(message, db, *parts)
    return True


async def on_start(message: Message, state: FSMContext, db: Db, command: CommandObject | None = None,
                   **data: Any) -> None:
    """`/start` знакомого, с параметром и без: ссылка со своим экраном — он, иначе заново — с главной."""
    if main_of(data) is None:
        return
    await state.clear()
    payload = ((command.args if command is not None else "") or "").strip()
    if payload and await _open(message, payload, db, {**data, "state": state}):
        return
    bot, chat = _bot_of(message), message.chat.id
    await show.purge_menus(bot, db, chat)
    await show.cleanup_content(bot, db, chat)
    await show_main(bot, chat, state=state, db=db, **data)


async def on_start_stranger(message: Message, state: FSMContext, command: CommandObject, **data: Any) -> None:
    """`/start` незнакомца: параметр ссылки — код приглашения; ссылка на список кодом не бывает."""
    await state.clear()
    payload = (command.args or "").strip()
    if not payload or links.is_list(payload):
        await message.answer(words.COLD_START)
        return
    await _claim(message, payload, state=state, **data)


async def on_code(message: Message, state: FSMContext, command: CommandObject, **data: Any) -> None:
    """`/code КОД` незнакомца."""
    await state.clear()
    code = (command.args or "").strip()
    if not code:
        await message.answer(words.CODE_NO_ARG)
        return
    await _claim(message, code, state=state, **data)


async def _claim(message: Message, code: str, *, link: Link, gate: Gate, actor: str, **data: Any) -> None:
    bot, user = _bot_of(message), message.from_user
    label = ((user.full_name or user.username or "") if user is not None else "").strip()[:LABEL_MAX]
    handle = ((user.username or "") if user is not None else "").strip()[:HANDLE_MAX]
    if not _CODE_MIN <= len(code) <= _CODE_MAX:
        await message.answer(words.CODE_INVALID)
        return
    identity = link.of(identity_api.Api, "identity")
    try:
        # адаптер — номер своего бота: Telegram даёт его тем же числом в токене и в `getMe`
        claimed = await identity.claim(code, label, handle, f"telegram:{bot.id}")
    except RemoteError as e:
        if e.name != "failed":
            raise
        await message.answer(words.CODE_INVALID)
        return
    gate.forget(actor)
    db: Db = data["db"]
    if claimed.purpose == "profile":
        await show.send_menu_to(bot, db, message.chat.id, words.ACTIVATION_OK_HELP, client_kb.help_menu(initial=True))
        return
    if claimed.purpose == "holder" and claimed.target is not None:
        # цель кода передачи — устройство: его имя приветствие и называет
        device = await link.of(devices_api.Api, "devices").get(claimed.target)
        await show.send_menu_to(bot, db, message.chat.id, holder_words.greeting(device.name),
                                client_kb.help_menu(initial=True, guest=True))
        return
    who = await link.of(access_api.Api, "access").whoami()
    word = route(who)
    if word is None:
        return
    data.update(who=who, role=word)
    await show_main(bot, message.chat.id, link=link, gate=gate, actor=actor, **data)


def _no_text(cb: CallbackQuery) -> bool:
    """Под кнопкой — QR (анимация) или файл: подпись есть, текста нет."""
    msg = cb.message
    return isinstance(msg, Message) and (msg.animation is not None or msg.document is not None)


async def _main_in_place(cb: CallbackQuery, state: FSMContext, db: Db, data: dict[str, Any], *,
                         answer_first: bool) -> None:
    if main_of(data) is None:
        raise SkipHandler()
    await state.clear()
    if answer_first:
        await cb.answer()                              # спиннер гаснет сразу, сборка главной — чтения агента
    bot, chat, mid = show.origin(cb)
    parts = await render_main(**screens.context(data, chat_id=chat, state=state, db=db))
    if parts is not None:
        held = await show.cleanup_content(bot, db, chat, keep=mid)    # сообщение под кнопкой становится главной
        if mid in held and _no_text(cb):
            # правка текстом у QR и файла не пройдёт: без удаления ключ остался бы в чате без кнопок
            await show.drop_pressed(cb, db)
            await show.send_menu_to(bot, db, chat, *parts)
        else:
            await show.edit_nav(cb, db, *parts)
    if not answer_first:
        await cb.answer()


async def on_menu_main(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """«⬅️ В меню»: главная на месте сообщения под кнопкой, выданное по пути убрано."""
    await _main_in_place(cb, state, db, data, answer_first=True)


async def on_holder_main(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Выход держателя на его главную (`FriendCB(refresh)`: «⬅️ В меню» его экранов и «✅ Настрою сам»): то же,
    что «⬅️ В меню», но нажатие гаснет после правки — как у держателя было всегда."""
    await _main_in_place(cb, state, db, data, answer_first=False)


def make_router(word: str) -> Router:
    """Свой маршрутизатор на каждый диспетчер. `word` — роль установки: активация незнакомца — только у
    сервера (у шлюза кодов приглашений нет)."""
    router = Router(name="home")
    if roles.of(word) is not GATEWAY:
        router.message(CommandStart(), RoleFilter(ACTIVATION))(on_start_stranger)
        router.message(Command("code"), RoleFilter(ACTIVATION))(on_code)
    router.message(CommandStart(), RoleFilter(*KNOWN))(on_start)
    router.callback_query(Menu.filter(F.action == "main"), RoleFilter(*KNOWN))(on_menu_main)
    if roles.of(word) is not GATEWAY:
        router.callback_query(Menu.filter(F.action == "refresh"), RoleFilter(ADMIN))(admin_panel.on_refresh)
    else:
        router.callback_query(GwCB.filter(F.action == "panel"), RoleFilter(*KNOWN))(on_menu_main)
        router.callback_query(GwCB.filter(F.action == "refresh"), RoleFilter(*KNOWN))(gateway_panel.on_refresh)
    router.callback_query(FriendCB.filter(F.action == "refresh"), RoleFilter(INVITED))(on_holder_main)
    return router


__all__ = ["GATEWAY_MAIN", "KNOWN", "MAINS", "Main", "main_of", "make_router", "on_code", "on_holder_main",
           "on_menu_main", "on_start", "on_start_stranger", "render_main", "show_main"]
