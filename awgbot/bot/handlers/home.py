"""home.py — `/start`, `/code` и главная роли: одна точка входа в меню.

Главная — по слову маршрута входа (`admin`, `client`, `invited`): таблица
`MAINS` держит сборщик главной на слово, строку дописывает раздел роли. Слова без строки главной не получают:
`/start` им — тишина, устаревшая кнопка только гаснет. Сборщик — `async main(**ctx) -> (текст, клавиатура) |
None`; `ctx` — данные обновления (`who`, `role`, `clock`, `db`, `link`, `br`, …) и место показа `place`. Он же — вид `main`
реестра экранов: туда возвращается ввод, у которого экрана-контекста нет.

`/start` знакомого — «начать заново»: память диалога, все прошлые меню и служебные сообщения прочь, главная
новым сообщением; параметр ссылки, которого никто не разобрал, ведёт туда же. Ссылка на список (`list-…`) — снимок
на месте живого меню, если он у роли есть; `refresh` администратора сервера («обновлено … 🔄») — замер сейчас
и главная на месте живого меню; команда убирается
из чата. Ссылка на экран администратора сервера (`cl-<n>`), пользователя (`sub`) или гостя (`dev-<n>`; с меткой «-n» из уведомления —
новым сообщением внизу) — экран вида реестра на месте живого меню; экрана нет — служебное убрано и главная новым меню, история меню
цела. Ветка общая для всех видов: разделы только регистрируют вид. Параметр, который не ссылка, у пользователя и
гостя — код (`code.py`); у администратора — главная, как прежде. Незнакомцу (слово `activation`) — только
активация (`code.py`). `/code` незнакомца, пользователя и гостя — тоже `code.py`; посреди ввода раздела ввод
закрывается, и код разделу текстом не уходит.

«🔄 Обновить» сообщений администратора (`Menu(refresh)`) — замер и главная правкой сообщения под
кнопкой. «⬅️ В меню» (`Menu(main)`) знакомого и выход держателя на его главную (`FriendCB(refresh)`, в том числе
«✅ Настрою сам» после активации) — главная правкой сообщения под кнопкой, диалог сброшен; у слова без главной
нажатие идёт дальше — к устаревшей кнопке. Под выданным QR или файлом (служебное без текста — главной ему не стать)
выход удаляет это сообщение вместе с прочим служебным, и главная приходит новым: ключ в чате не остаётся.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Final

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.bot import media, screens, show, tidy
from awgbot.bot import links as screen_links
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import FriendCB, Menu
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers import code, friend
from awgbot.bot.handlers.admin import panel as admin_panel
from awgbot.bot.handlers.client import main as client_main
from awgbot.bot.keyboards import bar as bar_kb
from awgbot.bot.lists import snap
from awgbot.bot.middleware import ACTIVATION, ADMIN, CLIENT, INVITED
from awgbot.bot.place import Place
from awgbot.bot.store import Db
from awgbot.render import links

Main = Callable[..., Awaitable[screens.Parts | None]]

KNOWN: Final = (ADMIN, CLIENT, INVITED)   # слова маршрута знакомого

# слово → сборщик главной; строки дописывают разделы ролей
MAINS: dict[str, Main] = {ADMIN: admin_panel.render, CLIENT: client_main.render, INVITED: friend.render}
# слово → разбор ссылок на его экраны
_SCREENS: dict[str, Callable[[str], tuple[str, int] | None]] = {ADMIN: screen_links.parse_admin,
                                                                CLIENT: screen_links.parse_client,
                                                                INVITED: screen_links.parse_guest}
# слово главной → замер по ссылке «обновлено … 🔄»
_REFRESH: dict[str, Callable[[Link], Awaitable[None]]] = {ADMIN: admin_panel.refresh}


def _key(ctx: dict[str, Any]) -> str:
    return str(ctx.get("role") or "")


def main_of(ctx: dict[str, Any]) -> Main | None:
    """Сборщик главной для данных обновления; `None` — у слова главной нет."""
    return MAINS.get(_key(ctx))


def screen_of(ctx: dict[str, Any], payload: str) -> tuple[str, int] | None:
    """(вид экрана, ref) по параметру ссылки без метки «-n» — у роли из данных обновления; `None` — у роли по нему
    экрана нет."""
    parse = _SCREENS.get(_key(ctx))
    return None if parse is None else parse(payload)


def measure_of(ctx: dict[str, Any]) -> Callable[[Link], Awaitable[None]] | None:
    """Замер по «обновлено … 🔄» главной роли; `None` — у роли его нет."""
    return _REFRESH.get(_key(ctx))


async def render_main(**ctx: Any) -> screens.Parts | None:
    found = main_of(ctx)
    return None if found is None else await found(**ctx)


async def _main_screen(ref: int, **ctx: Any) -> screens.Parts | None:
    return await render_main(**ctx)


screens.register("main", _main_screen)


async def show_main(bot: Bot, place: Place, /, *, silent: bool = False, **data: Any) -> None:
    """Главная роли новым сообщением на место `place` (прежнее живое меню гаснет). `data` — данные обновления как есть
    (служебные имена снимает `screens.context`); у слова без главной — ничего. `silent` — без звука."""
    parts = await render_main(**screens.context(data, place=place))
    if parts is None:
        return
    db: Db = data["db"]
    await show.send_menu_to(bot, db, place, *parts, silent=silent)


def _bot_of(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    return message.bot


async def _open(message: Message, payload: str, db: Db, data: dict[str, Any]) -> bool:
    """Ссылка, у которой есть свой экран: список — вид роли (ставший экраном раздела — экран реестра); `refresh`
    администратора сервера — замер и главная на месте живого меню. `False` — ссылку никто не разобрал."""
    listed = links.parse(payload)
    # список, ставший экраном раздела, открывает реестр экранов (ниже), а не рамка «всего списка»
    if listed is not None and screen_of(data, screen_links.strip_new(payload)[0]) is None:
        return await snap.open_link(message, db, listed, **data)
    if payload != links.REFRESH:
        bare, new = screen_links.strip_new(payload)
        screen = screen_of(data, bare)
        if screen is None:
            return False
        if await show.show_screen(message, db, *screen, new=new, **data):
            return True
        # ссылка своя, а экрана нет: команда уже убрана, служебное — тоже, главная новым меню (прежнее гаснет);
        # история меню остаётся — стирает её только «начать заново»
        bot, place = _bot_of(message), Place.of(message)
        await tidy.cleanup_content(bot, db, place)
        await show_main(bot, place, db=db, **data)
        return True
    measure = measure_of(data)
    if measure is None:
        return False
    await measure(data["link"])
    parts = await render_main(**screens.context(data, place=Place.of(message), db=db))
    if parts is None:
        return False
    await tidy.forget_secret(message)
    await show.show_parts(message, db, *parts)
    return True


def _linked(payload: str) -> bool:
    """Параметр — ссылка на экран, список или «перечитать», хотя бы и чужой роли: кодом она не бывает."""
    return payload == links.REFRESH or screen_links.is_screen(screen_links.strip_new(payload)[0])


async def on_start(message: Message, state: FSMContext, db: Db, command: CommandObject | None = None,
                   **data: Any) -> None:
    """`/start` знакомого, с параметром и без: ссылка со своим экраном — он; не ссылка у пользователя и гостя —
    код; иначе заново — с главной."""
    if main_of(data) is None:
        return
    await state.clear()
    payload = ((command.args if command is not None else "") or "").strip()
    if payload and await _open(message, payload, db, {**data, "state": state}):
        return
    if payload and code.takes(data) and not _linked(payload):
        # код — по исходному параметру: метка «-n» снимается только со ссылок
        await code.claim(message, payload, show_main, state=state, db=db, **data)
        return
    bot, place = _bot_of(message), Place.of(message)
    await tidy.purge_menus(bot, db, place)
    await tidy.cleanup_content(bot, db, place)
    await show_main(bot, place, state=state, db=db, **data)


async def on_start_stranger(message: Message, state: FSMContext, command: CommandObject, **data: Any) -> None:
    """`/start` незнакомца: параметр ссылки — код приглашения."""
    await state.clear()
    await code.start_stranger(message, (command.args or "").strip(), show_main, state=state, **data)


async def on_code(message: Message, state: FSMContext, command: CommandObject, **data: Any) -> None:
    """`/code КОД` незнакомца, пользователя и гостя: ввод раздела, если был открыт, закрыт — код ему не уходит."""
    await state.clear()
    await code.command(message, (command.args or "").strip(), show_main, state=state, **data)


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
    bot, place, mid = show.origin(cb)
    parts = await render_main(**screens.context(data, place=place, state=state, db=db))
    if parts is not None:
        held = await tidy.cleanup_content(bot, db, place, keep=mid)    # сообщение под кнопкой становится главной
        if mid in held and _no_text(cb):
            # правка текстом у QR и файла не пройдёт: без удаления ключ остался бы в чате без кнопок
            await show.drop_pressed(cb, db)
            await show.send_menu_to(bot, db, place, *parts)
        else:
            await media.screen(cb, db, *parts)          # картинка с кнопкой (шаг гайда) уходит, а не гаснет
    if not answer_first:
        await cb.answer()


async def on_menu_main(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """«⬅️ В меню»: главная на месте сообщения под кнопкой, выданное по пути убрано."""
    await _main_in_place(cb, state, db, data, answer_first=True)


async def on_holder_main(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Выход держателя на его главную (`FriendCB(refresh)`: «⬅️ В меню» его экранов и «✅ Настрою сам»): то же,
    что «⬅️ В меню», но нажатие гаснет после правки — как у держателя было всегда."""
    await _main_in_place(cb, state, db, data, answer_first=False)


async def on_here(cb: CallbackQuery, **_: Any) -> None:
    """Текущий раздел панели в его корне: экран уже тот же, а правку тем же Telegram отвергает — только снять
    спиннер."""
    await cb.answer()


def make_router() -> Router:
    """Свой маршрутизатор на каждый диспетчер."""
    router = Router(name="home")
    router.message(CommandStart(), RoleFilter(ACTIVATION))(on_start_stranger)
    router.message(Command("code"), RoleFilter(ACTIVATION, *code.TAKERS))(on_code)
    router.message(CommandStart(), RoleFilter(*KNOWN))(on_start)
    router.callback_query(Menu.filter(F.action == "main"), RoleFilter(*KNOWN))(on_menu_main)
    router.callback_query(Menu.filter(F.action == bar_kb.HERE.action), RoleFilter(*KNOWN))(on_here)
    router.callback_query(Menu.filter(F.action == "refresh"), RoleFilter(ADMIN))(admin_panel.on_refresh)
    router.callback_query(FriendCB.filter(F.action == "refresh"), RoleFilter(INVITED))(on_holder_main)
    return router


__all__ = ["KNOWN", "MAINS", "Main", "main_of", "make_router", "measure_of", "on_code", "on_here",
           "on_holder_main", "on_menu_main", "on_start", "on_start_stranger", "render_main", "screen_of", "show_main"]
