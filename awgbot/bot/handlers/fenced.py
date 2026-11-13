"""handlers/fenced.py — загородка лишённого кворума лидера (кворум резерва):
админу доступен только раздел «🛟 Резерв» и его действия (карточка, переезд кнопкой,
возврат, С9); всё остальное —
всплывашка Т-К10. Роутер стоит ДО админских, как загородка гостя, и до
кнопок уведомлений (reply_commands); действует только пока агент говорит
«лишён кворума» (`reserve.fenced`).

Загородка — белый список, а не перечень закрытых кнопок: новая кнопка вне
раздела закрыта сама, без правки этого файла (перечень пропускал удаление
устройства, блокировку, паузу, кнопки уведомлений — их действие в базе под
следованием не записывалось, а на хосте уже совершалось).

Загородка — удобство, а не правило: действию вне раздела на сервере без кворума
отказывает сам агент, кто бы его ни позвал, — здесь человек слышит об этом сразу,
до похода к агенту. Поэтому «не узнал» загородку не открывает: чтение не удалось —
кнопка вне раздела дальше не идёт, человек слышит, что случилось (агент не
отвечает — заглушка, отказал — слова отказа), как от любого экрана."""
from __future__ import annotations

from typing import Any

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
    """Лишён ли сервер кворума — чтением модуля резерва. Агента или модуля резерва в сборке нет —
    ограждения не бывает. Чтение не удалось — отказ наружу: решает тот, кто спрашивал."""
    reserve = getattr(agent, "reserve", None)
    if reserve is None:
        return False
    return bool(await reserve.fenced())


async def _closed(agent) -> dict[str, Any] | bool:
    """Ответ фильтра: `False` — ограждения нет, событие идёт дальше; иначе событие остаётся здесь,
    а обработчику — `unread`: почему ограждение не прочитано (`None` — прочитано, сервер лишён кворума)."""
    try:
        return {"unread": None} if await _fenced(agent) else False
    except Exception as e:                                    # noqa: BLE001 — любой сбой чтения: «не узнал»
        return {"unread": e}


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


async def _outside_reserve(cb: CallbackQuery, agent=None, **_) -> dict[str, Any] | bool:
    return False if allowed(cb.data) else await _closed(agent)


@router.callback_query(_outside_reserve)
async def outside_reserve(cb: CallbackQuery, unread: BaseException | None = None, **_):
    if unread is not None:
        raise unread                                          # не узнал — общим путём отказов бота (bot/errors.py)
    await cb.answer(qt.ADMIN_FENCED, show_alert=True)


async def _fenced_filter(event, agent=None, **_) -> dict[str, Any] | bool:
    return await _closed(agent)


@router.message(_fenced_filter, F.document, StateFilter(None))
async def document(message: Message, unread: BaseException | None = None, **_):
    if unread is not None:
        raise unread
    await message.answer(qt.ADMIN_FENCED)


__all__ = ["router", "FENCED_SECTIONS", "MENU_ALLOWED", "FREE", "allowed"]
