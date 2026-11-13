"""handlers/fenced.py — загородка лишённого кворума лидера (кворум резерва):
админу доступен только раздел «🛟 Резерв» и его действия (карточка, переезд кнопкой,
возврат, С9); всё остальное —
всплывашка Т-К10. Роутер стоит ДО админских, как загородка гостя, и до
кнопок уведомлений (reply_commands); действует только пока агент говорит
«лишён кворума» (`reserve.fenced`).

Загородка — белый список, а не перечень закрытых кнопок: новая кнопка вне
раздела закрыта сама, без правки этого файла (перечень пропускал удаление
устройства, блокировку, паузу, кнопки уведомлений — их действие в базе под
следованием не записывалось, а на хосте уже совершалось)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message

from awgbot.bot.callbacks import CancelCB, HideCB, ListCB, Menu, PageCB, PeerCB, RsvCB, SetCB
from awgbot.bot.filters import RoleFilter
from awgbot.bot.texts.reserve import quorum as qt

router = Router(name="fenced")
router.message.filter(RoleFilter("admin"))
router.callback_query.filter(RoleFilter("admin"))

# разделы настроек, доступные лишённому кворума: корень и «🛟 Резерв»
FENCED_SECTIONS = frozenset({"root", "rsv"})
MENU_ALLOWED = frozenset({"main", "refresh"})
# кнопки, открытые целиком: раздел «🛟 Резерв» и экран админа второго сервера,
# листание, «весь список», «Скрыть», «✖️ Отмена» (листание отдаёт свой колбэк
# заново через диспетчер — тот снова идёт мимо загородки)
FREE: tuple[type[CallbackData], ...] = (RsvCB, PeerCB, PageCB, ListCB, HideCB, CancelCB)


async def _fenced(agent) -> bool:
    """Лишён ли сервер кворума — чтением модуля резерва. Модуля нет в сборке, агента нет или чтение
    не удалось — загородки нет: так было и у прежней проверки (не узнать — не закрывать администратору
    всё, кроме резерва)."""
    if agent is None:
        return False
    try:
        return bool(await agent.reserve.fenced())
    except Exception:                                         # noqa: BLE001
        return False


def _unpack(cls: type[CallbackData], data: str):
    try:
        return cls.unpack(data)
    except (TypeError, ValueError):
        return None


def allowed(data: str | None) -> bool:
    """Кнопка лишённому кворума доступна: раздел «🛟 Резерв» и служебные."""
    data = data or ""
    for cls in FREE:
        if _unpack(cls, data) is not None:
            return True
    sec = _unpack(SetCB, data)
    if sec is not None:
        return sec.sec in FENCED_SECTIONS
    menu = _unpack(Menu, data)
    return menu is not None and menu.action in MENU_ALLOWED


async def _outside_reserve(cb: CallbackQuery, agent=None, **_) -> bool:
    return not allowed(cb.data) and await _fenced(agent)


@router.callback_query(_outside_reserve)
async def outside_reserve(cb: CallbackQuery, **_):
    await cb.answer(qt.ADMIN_FENCED, show_alert=True)


async def _fenced_filter(event, agent=None, **_) -> bool:
    return await _fenced(agent)


@router.message(_fenced_filter, F.document, StateFilter(None))
async def document(message: Message, **_):
    await message.answer(qt.ADMIN_FENCED)


__all__ = ["router", "FENCED_SECTIONS", "MENU_ALLOWED", "FREE", "allowed"]
