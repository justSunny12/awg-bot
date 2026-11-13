"""handlers/guest.py — загородка гостевого экземпляра: экраны и действия, которых у его роли нет,
отвечают всплывашкой Т-РГ2, экран остаётся без изменений.

Гостевой экземпляр бот узнаёт по возможности `guest` в привете агента: диспетчер этой роли
(`routers.role_of`) включает роутер ДО админских, у диспетчера сервера его нет. Обработчики
пользователей сюда не доходят: фильтр роли — admin; администратор на резерве по-прежнему ведёт
профили и устройства.

Что закрыто, решают два места; перечня операций бот не держит (кроме двух кнопок уведомлений ниже):
- операции агента, которые гостевому экземпляру закрыты, отказывают кодом `failed{why: guest}`, а бот
  говорит на него те же слова, что эта всплывашка (`texts/refusals/common`), — у любой операции, в
  любом обработчике;
- роутер ниже закрывает целые области, которых у роли гостя нет: разделы «⚙️ Настроек» — по словарю
  роли (`roles.GUEST.settings_root`), шлюзы (слоты, подключение, пометка), обновления, действия пары,
  кроме возврата, и файл в чате (восстановление копии, конфигурация шлюза). Их экраны — чтения, которые
  агент гостевому экземпляру не закрывает (база гостя), или ещё прежний слой; отказ здесь — до них.

Кнопки уведомлений (NoteCB) разбирает reply_commands — он стоит раньше этого роутера и снимает кнопки до
действия; две хостовые («↩️ Вернуть запись» — запись DNS на адрес основы, прежним слоем; «🔁 Повторить» —
догон шлюзов) он отклоняет по GUEST_NOTES_REFUSED той же всплывашкой, кнопки остаются. Страховка за
всем — отказы тел прежнего слоя (HOST_ONLY) и агента."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.types import CallbackQuery, Message

from awgbot.bot.callbacks import GwJoinCB, GwMarkCB, GwSlotCB, RsvCB, SetCB, UpdateCB
from awgbot.bot.filters import RoleFilter
from awgbot.bot.roles import GUEST
from awgbot.bot.texts.reserve import guest as gt

router = Router(name="guest")
router.message.filter(RoleFilter("admin"))
router.callback_query.filter(RoleFilter("admin"))

# разделы настроек, которые есть у гостя (корень и разделы словаря роли); остальные — хост основы
GUEST_SECTIONS = frozenset({"root", *GUEST.settings_root})
# действия карточки резерва на резерве: открыть и вернуть пользователей (этап возврата)
GUEST_RSV_ACTIONS = frozenset({"back", "back_yes", "refresh"})
# кнопки уведомлений, которые действуют на хост основы: отказ их действия пришёл бы уже после того, как
# reply_commands снял кнопки, а запись DNS ведёт прежний слой — его отказ звучит иначе
GUEST_NOTES_REFUSED = frozenset({"rsv_record_back", "gw_retry"})


async def refuse(cb: CallbackQuery) -> None:
    """Т-РГ2 всплывашкой; экран и кнопки остаются без изменений."""
    await cb.answer(gt.UNAVAILABLE, show_alert=True)


@router.callback_query(SetCB.filter(~F.sec.in_(GUEST_SECTIONS)))
async def settings_section(cb: CallbackQuery, **_):
    await refuse(cb)


@router.callback_query(RsvCB.filter(~F.action.in_(GUEST_RSV_ACTIONS)))
async def reserve_action(cb: CallbackQuery, **_):
    await refuse(cb)


@router.callback_query(UpdateCB.filter())
async def updates(cb: CallbackQuery, **_):
    await refuse(cb)


@router.callback_query(GwJoinCB.filter())
async def gw_join(cb: CallbackQuery, **_):
    await refuse(cb)


@router.callback_query(GwMarkCB.filter())
async def gw_mark(cb: CallbackQuery, **_):
    await refuse(cb)


@router.callback_query(GwSlotCB.filter())
async def gw_slot(cb: CallbackQuery, **_):
    await refuse(cb)


@router.message(F.document, StateFilter(None))
async def document(message: Message, **_):
    """Файл в чате админа — это восстановление копии или конфигурация шлюза:
    на резерве ни того, ни другого."""
    await message.answer(gt.UNAVAILABLE)


__all__ = ["router", "GUEST_SECTIONS", "GUEST_RSV_ACTIONS", "GUEST_NOTES_REFUSED", "refuse"]
