"""guest.py — раздел «🛟 Резерв» в госте над клиентом агента:
карточка со статусом (Т-РГ3) и «↩️ Вернуть пользователей», когда основа снова в
строю и рычаг «по кнопке» (сам возврат — этап возврата, здесь — экран); у бота
резерва — «✍️ Вернуть запись гостю» (слово гостю по локальному каналу — действием
модуля резерва). Корень «⚙️ Настроек» гостя (`settings_root_text`, его зовут по имени
из словаря роли) и экраны вне события — прежней сборкой (movebridge)."""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.agent.reserve.move.model import NO_LINK, STALE
from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.handlers.common import edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs, rsvmove as rm
from awgbot.bot.texts.refusals.reserve import GUEST_NO_LINK
from awgbot.bot.texts.reserve import guest as gt, section as st_t
from awgbot.proto.errors import ApiError

from .._router import router
from .movebridge import settings_root_text  # noqa: F401 — словарь роли гостя зовёт его по этому имени


async def root_text(agent) -> str:
    """Текст корня «⚙️ Настроек» на резерве — карточка резерва (Т-РГ3)."""
    return gt.settings_text(rm.guest_dict(await agent.reserve.guest_card()))


async def guest_screen(agent):
    return await rm.guest_parts(agent)


async def _own_ip(agent, record: str) -> str:
    """Адрес основы для диалога возврата: есть запись — чтением «🌐 DNS-записи» (резолв тела без
    записи); отказ резолва или состояния — пусто, как у прежней карточки."""
    if not record:
        return ""
    try:
        return (await agent.reserve.dns()).own_ip
    except ApiError:
        return ""


@router.callback_query(RsvCB.filter(F.action == "back"))
async def back_ask(cb: CallbackQuery, agent, **_):
    """«↩️ Вернуть пользователей»: в госте — диалог Т-Р11; у основы
    (возврат по кнопке, Т-РУ6б) — ветка move.py. Один обработчик на оба: aiogram
    останавливается на первом совпавшем, и второй был бы недостижим."""
    if "guest" not in agent.caps:                    # по привету агента
        from . import move
        await move.back_ask(cb, agent)
        return
    card = await agent.reserve.guest_card()
    if not card.can_return:
        await cb.answer("Сервер ещё не в строю — вернуть пользователей пока нельзя", show_alert=True)
        return
    own = await _own_ip(agent, card.record)
    await edit(cb, gt.return_dialog(rm.guest_dict(card, own_ip=own)), rkb.confirm_return())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "back_yes"))
async def back_go(cb: CallbackQuery, agent, **_):
    if "guest" not in agent.caps:                    # по привету агента
        from . import move
        await move.back_go(cb, agent)
        return
    try:
        await agent.reserve.guest_back()
    except ApiError as e:
        if e.name != "failed" or e.data.get("why") != NO_LINK:
            raise
        await cb.answer(GUEST_NO_LINK, show_alert=True)
        return
    await edit(cb, *await guest_screen(agent))
    await cb.answer("Просьба о возврате отправлена")


# ── бот резерва: вернуть запись гостевому экземпляру ────────────────────────

@router.callback_query(RsvCB.filter(F.action == "rearm"))
async def rearm_ask(cb: CallbackQuery, agent, **_):
    """«✍️ Вернуть запись гостю» в карточке бота резерва: гостевой экземпляр второй стороны только
    читает, а она недоступна — диалог с ценой. Роутер раздела пускает только администратора этого
    сервера (не роль администратора второго): решение о данных, которые лежат у него."""
    ask = await agent.reserve.rearm_ask()
    if not ask.ok:
        await edit(cb, *await rs.screen(agent, cb.bot))
        await cb.answer(st_t.REARM_STALE, show_alert=True)
        return
    await edit(cb, st_t.rearm_dialog(ask.name, ask.at, tg=ask.tg), rkb.confirm_rearm())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "rearm_yes"))
async def rearm_go(cb: CallbackQuery, agent, **_):
    """«Да»: канал к гостю, условия заново и снятие факта одним шагом (второе нажатие слова гостю не
    даёт), слово `takeover{rearm}` гостю по локальному каналу напрямую — итог нужен здесь: слово не
    ушло или гость не ответил «пишу», и факт возвращается, а человек видит, что связи нет (всё —
    действием модуля резерва). Telegram (если основа его забирала) слушатель канала возвращает гостю по
    его ответу — после права записи; часть правок хвоста гостя заменена более поздними решениями
    второго сервера — всплывашка называет их число."""
    try:
        got = await agent.reserve.rearm()
    except ApiError as e:
        why = e.data.get("why") if e.name == "failed" else None
        if why == STALE:
            await edit(cb, *await rs.screen(agent, cb.bot))
            await cb.answer(st_t.REARM_STALE, show_alert=True)
            return
        if why == NO_LINK:
            await cb.answer(st_t.REARM_NO_LINK, show_alert=True)
            return
        raise
    await edit(cb, *await rs.screen(agent, cb.bot))
    if got.superseded:
        # имя основы — как записано у пары: запасное слово имени второго сервера здесь — «резерв», а
        # второй стороной у резерва стоит основа; нет имени — словами, как в сводке
        await cb.answer(ui.toast(st_t.rearm_done_superseded(got.superseded, got.name)), show_alert=True)
        return
    await cb.answer(st_t.REARM_DONE)


@router.callback_query(RsvCB.filter(F.action == "refresh"))
async def refresh(cb: CallbackQuery, agent, **_):
    if "guest" not in agent.caps:                    # по привету агента
        await cb.answer()
        return
    await edit(cb, *await guest_screen(agent))
    await cb.answer()
