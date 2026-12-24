"""issue.py — выдача настроек по нажатию, одна на все роли: «🔗 Ссылка / 🔳 QR / 📄 Файл» с главной (`start`), выбор
устройства (`choose`) и кнопки одного устройства (`one`) — из выбора, карточки, уведомления, шага гайда. Чем роли
отличаются — чьи кнопки, куда выход, что сказать, когда выдавать нечего, — говорит раздел (`Way`).

С главной: под выдачу нет ничего — всплывашка; одно устройство — сразу выдача, подписи не читаются; несколько — выбор,
подписи второй пачкой.

Выдача одного устройства: устройство без закрытого ключа на сервере — диалог «удали и добавь заново» на месте; иначе
конфиг читается до того, как нажатое уходит: любой отказ — всплывашка с причиной, меню на месте, ничего не удалено.
Удалось — нажатое прочь, содержимое — следом; сорвалась отправка, а другого живого меню
нет, — сообщение с выходом в меню. С выходом (`Way.finisher`) присланное — живое меню; без него —
содержимое без кнопок, дальше ведёт раздел. Действий здесь нет.

Секрет уходит на нажатие один раз: обновления чата разбираются параллельно, и нажатое берётся первым шагом, до чтений
агента (`dialog.pressing`); второе нажатие того же сообщения — пока первое читает, выдаёт и после выдачи — получает
только всплывашку устаревшей кнопки: новая главная погасила бы только что выданное, и ключ остался бы в чате без
выхода. Отказ до ухода нажатого снимает взятие — повтор выдаёт; после — не снимает. Нажатого в чате уже нет — выдачи
нет.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.agent.access.model import Who
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import GATEWAY, NO_KEY
from awgbot.agent.devices.model import NO_DEVICE, Device
from awgbot.bot import dialog, errors, issue, paging, show, tidy, ui
from awgbot.bot.agent import Link
from awgbot.bot.devices import read
from awgbot.bot.keyboards import issue as kb
from awgbot.bot.store import Db, nav
from awgbot.proto.errors import RemoteError
from awgbot.render import chat as chat_words
from awgbot.render import device_label
from awgbot.render import issue as words
from awgbot.render.devices import terms

log = logging.getLogger("awgbot.bot.devices")

# отказы выдачи: устройства нет, оно в слоте шлюза, ключа у сервера нет
REFUSED: Final = {**read.GONE, GATEWAY: terms.GATEWAY_LOCKED, NO_KEY: words.NO_KEY}


@dataclass(frozen=True)
class Way:
    """Выдача глазами раздела."""
    button: Callable[[str, int], ui.Cb]                 # кнопка выдачи `действие` устройству — в выборе
    menu: ui.Cb                                         # главная роли: выход выбора и диалога устройства без ключа
    nothing: str                                        # всплывашка: под выдачу нет ни одного устройства
    held: bool = True                                   # под выдачу идут и переданные человеку
    finisher: InlineKeyboardMarkup | None = None        # выход под выданным; None — дальше ведёт раздел
    mine: Callable[[Device], bool] | None = None        # чьи устройства выдаёт экран (`one`); None — решает агент


def title(d: Device) -> str:
    return device_label.title(d.name, keyed=d.keyed, address=d.address)


async def _once(cb: CallbackQuery, state: FSMContext,
                work: Callable[[dialog.Press], Awaitable[Device | None]]) -> Device | None:
    """Работа над нажатым, взятым до чтений агента; взято уже — устаревшая кнопка. Отказ — словами выдачи."""
    try:
        async with dialog.pressing(state, show.origin(cb)[2]) as taken:
            return await work(taken)
    except dialog.Taken:
        await cb.answer(chat_words.STALE_MENU)
    except RemoteError as e:
        await read.refused(cb, e, REFUSED)
    return None


async def _give(cb: CallbackQuery, db: Db, link: Link, d: Device, action: str, way: Way,
                taken: dialog.Press) -> Device | None:
    """Выдача одного устройства. Отказ чтения конфига — наружу, до того как нажатое ушло."""
    if not d.keyed:
        await show.edit(cb, db, words.unmanaged(title(d)), kb.unmanaged(int(d.id), way.menu))
        await cb.answer()
        return None
    target = cb.message
    if not isinstance(target, Message):
        raise RuntimeError("callback query without an accessible message")
    cfg = await link.of(configs_api.Api, "configs").of_device(int(d.id))
    # с запроса удаления Telegram мог нажатое уже убрать: повтор по срыву дальше прислал бы ключ второй раз
    taken.seal()
    go, gone = await issue.vacate(cb, db)
    if not go:
        await cb.answer(chat_words.STALE_MENU)
        return None
    try:
        await issue.send(target, db, cfg, title(d), kb.kind(action), finisher=way.finisher, gone=gone)
    except Exception as e:                                 # noqa: BLE001 — нажатого уже нет: без меню не оставить
        bot, place, _mid = show.origin(cb)
        if gone is not None:
            await tidy.forget_nav_if(db, place, gone)      # указатель на удалённое нажатое снимала бы выдача
        if await db.run(nav.live, place) is not None:
            raise                                          # живым было другое сообщение: его кнопки на месте
        log.warning("выдача: содержимое не ушло (%s)", type(e).__name__)
        await show.send_menu_to(bot, db, place, words.FAILED, ui.rows(ui.to_menu(way.menu)))
        await cb.answer()
        return None
    try:
        await cb.answer()
    except Exception as e:                                 # noqa: BLE001 — ключ уже в чате, раздел обязан это знать
        log.info("выдача: ответ на нажатие не ушёл (%s)", type(e).__name__)
    return d


async def _pick(cb: CallbackQuery, db: Db, link: Link, who: Who, found: read.Stock, action: str, way: Way,
                exit_: ui.Button) -> None:
    """Выбор устройства под выдачу."""
    rows = await read.rows(link, who, found)
    await show.edit(cb, db, words.pick_header(kb.kind(action)),
                    kb.pick(rows, lambda device: way.button(action, device), render=str(cb.data or ""),
                            page=paging.page_of(show.origin(cb)[1], kb.SCREEN), exit_=exit_))
    await cb.answer()


async def start(cb: CallbackQuery, db: Db, state: FSMContext, link: Link, who: Who, action: str,
                way: Way) -> Device | None:
    """Ряд выдачи главной. Ответ — выданное устройство; `None` — выдачи не было, нажатию уже отвечено."""
    async def work(taken: dialog.Press) -> Device | None:
        found = await read.stock(link, who, held=way.held)
        if not found.devices:
            await cb.answer(way.nothing, show_alert=True)
            return None
        if len(found.devices) == 1:
            return await _give(cb, db, link, found.devices[0], action, way, taken)
        await _pick(cb, db, link, who, found, action, way, ui.to_menu(way.menu))
        return None
    return await _once(cb, state, work)


async def choose(cb: CallbackQuery, db: Db, link: Link, who: Who, action: str, way: Way, exit_: ui.Button) -> None:
    """Выбор всегда, и при одном устройстве; `exit_` — выход выбора."""
    try:
        found = await read.stock(link, who, held=way.held)
        if not found.devices:
            await cb.answer(way.nothing, show_alert=True)
            return
        await _pick(cb, db, link, who, found, action, way, exit_)
    except RemoteError as e:
        await read.refused(cb, e, REFUSED)


async def one(cb: CallbackQuery, db: Db, state: FSMContext, link: Link, device: int, action: str,
              way: Way) -> Device | None:
    """Выдача устройству `device`. Ответ — как у `start`."""
    async def work(taken: dialog.Press) -> Device | None:
        d = await read.device(link, device)
        if way.mine is not None and not way.mine(d):
            await errors.tell(cb, read.GONE[NO_DEVICE])
            return None
        return await _give(cb, db, link, d, action, way, taken)
    return await _once(cb, state, work)


__all__ = ["REFUSED", "Way", "choose", "one", "start", "title"]
