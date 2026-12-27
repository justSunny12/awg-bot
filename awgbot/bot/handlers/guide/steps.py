"""steps.py — шаги установки по платформам (запуск — с выбора платформы) и шаги «🎛 VPN в шторку».

Шаг со скриншотом — картинка с подписью; смену текст ↔ картинка делает `media.screen`. Картинка грузится с диска один
раз на бота: дальше она идёт номером файла Telegram из ответа на первую отправку. Номера живут в памяти процесса —
перезапуск их стирает, и картинка загрузится ещё раз. Гайд из-под выданного кода за последним шагом установки
показывает «📶 Подключаемся»: устройство известно, код уже в чате. Шага с таким номером нет (кнопка гайда другой длины) — кнопка
устарела.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile

from awgbot.bot import media, show
from awgbot.bot.callbacks import GuideCB, HelpCB
from awgbot.bot.handlers.guide import common
from awgbot.bot.keyboards.guide import route
from awgbot.bot.keyboards.guide.connected import given_kb
from awgbot.bot.keyboards.guide.steps import step_kb
from awgbot.bot.store import Db
from awgbot.bot.tg.pictures import Photo
from awgbot.render.guide import connected
from awgbot.render.guide import steps as words

# скриншоты лежат в пакете рядом с кодом и едут в поставке вместе с ним
ASSETS: Final = Path(__file__).resolve().parents[3] / "assets" / "guides"
IMAGES: Final = {("apple", 1): "apple_region_1.jpg",          # Настройки → Контент и покупки → Страна
                 ("apple", 2): "apple_region_2.jpg",          # Казахстан в списке
                 ("apple", 3): "apple_region_3.jpg"}          # форма адреса и оплаты
GUIDES: Final = (*route.PLATFORMS, route.TOGGLE)

# (бот, файл) → номер файла Telegram: номер действует только у того бота, который файл загрузил
_files: dict[tuple[int, str], str] = {}


def _photo(bot: int, guide: str, step: int) -> Photo | None:
    name = IMAGES.get((guide, step))
    if name is None:
        return None
    return _files.get((bot, name)) or FSInputFile(ASSETS / name)


async def _show(cb: CallbackQuery, db: Db, role: str, guide: str, step: int, device: int = 0, kind: str = "") -> None:
    text = words.text(guide, step)
    if text is None:
        raise SkipHandler()
    bot = show.origin(cb)[0].id
    sent = await media.screen(cb, db, text, step_kb(guide, step, guest=common.guest(role), device=device, kind=kind),
                              _photo(bot, guide, step), same=True)
    name = IMAGES.get((guide, step))
    if name is not None and sent is not None and sent.photo:
        _files[(bot, name)] = sent.photo[-1].file_id
    await cb.answer()


async def on_launch(cb: CallbackQuery, callback_data: HelpCB, state: FSMContext, db: Db, role: str = "",
                    **_: Any) -> None:
    """Платформа выбрана: первый шаг её гайда; прежний диалог закрыт."""
    await state.clear()
    await _show(cb, db, role, callback_data.platform, 0)


async def on_step(cb: CallbackQuery, callback_data: GuideCB, state: FSMContext, db: Db, role: str = "",
                  **_: Any) -> None:
    guide, step, device, kind = callback_data.guide, callback_data.step, callback_data.dev, callback_data.kind
    if step == route.GIVEN and guide in route.NEXT and device and kind in connected.USE:
        await state.clear()
        # «Нет Google Play» — шаг боковой: возвращаться — к тому, где «Установил»
        back = route.INSTALLED.get(guide, words.count(guide) - 1)
        await media.screen(cb, db, connected.given(kind), given_kb(guide, back, device, kind, guest=common.guest(role)),
                           same=True)
        await cb.answer()
        return
    if words.text(guide, step) is None:
        raise SkipHandler()
    await state.clear()
    await _show(cb, db, role, guide, step, device, kind)


def make_router() -> Router:
    router = Router(name="guide.steps")
    router.callback_query(HelpCB.filter(F.platform.in_(route.PLATFORMS)))(on_launch)
    router.callback_query(GuideCB.filter(F.guide.in_(GUIDES)))(on_step)
    return router


__all__ = ["ASSETS", "GUIDES", "IMAGES", "make_router"]
