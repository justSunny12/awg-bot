"""guest.py — раздел «🛟 Резерв» в госте:
карточка со статусом (Т-РГ3) и «↩️ Вернуть пользователей», когда основа снова в
строю и рычаг «по кнопке» (сам возврат — этап возврата, здесь — экран); у бота
резерва — «✍️ Вернуть запись гостю» (слово гостю по локальному каналу)."""
from __future__ import annotations

from aiogram import F
from aiogram.types import CallbackQuery

from awgbot.bot import ui
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.handlers.common import call, edit
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.texts.reserve import guest as gt, section as st_t
from awgbot.common import config

from .._router import router
from ..render import _render


async def settings_root_text(services) -> str:
    """Текст корня «⚙️ Настроек» на резерве — карточка резерва (Т-РГ3); GUEST.root_text."""
    return gt.settings_text(await call(services.guest_screen_data))


async def guest_screen(services):
    d = await call(services.guest_screen_data)
    return gt.card_text(d), rkb.guest_card(can_return=bool(await call(services.guest_can_return)))


@router.callback_query(RsvCB.filter(F.action == "back"))
async def back_ask(cb: CallbackQuery, services, **_):
    """«↩️ Вернуть пользователей»: в госте — диалог Т-Р11; у основы
    (возврат по кнопке, Т-РУ6б) — ветка move.py. Один обработчик на оба: aiogram
    останавливается на первом совпавшем, и второй был бы недостижим."""
    if not config.GUEST:
        from . import move
        await move.back_ask(cb, services)
        return
    if not await call(services.guest_can_return):
        await cb.answer("Сервер ещё не в строю — вернуть пользователей пока нельзя", show_alert=True)
        return
    d = await call(services.guest_screen_data)
    await edit(cb, gt.return_dialog(d), rkb.confirm_return())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "back_yes"))
async def back_go(cb: CallbackQuery, services, **_):
    if not config.GUEST:
        from . import move
        await move.back_go(cb, services)
        return
    from awgbot.runtime.pairlink import guestctl
    c = guestctl.client()
    if c is None or not await c.send("back_req"):
        await cb.answer("Нет связи с ботом резерва — попробуй через минуту", show_alert=True)
        return
    await _render(cb, "rsv", services)
    await cb.answer("Просьба о возврате отправлена")


# ── бот резерва: вернуть запись гостевому экземпляру ────────────────────────

@router.callback_query(RsvCB.filter(F.action == "rearm"))
async def rearm_ask(cb: CallbackQuery, services, **_):
    """«✍️ Вернуть запись гостю» в карточке бота резерва: гостевой экземпляр второй стороны только
    читает, а она недоступна — диалог с ценой. Роутер раздела пускает только администратора этого
    сервера (не роль администратора второго): решение о данных, которые лежат у него."""
    if await call(services.reserve_guest_rearm_check):
        await _render(cb, "rsv", services)
        await cb.answer(st_t.REARM_STALE, show_alert=True)
        return
    ro = await call(services.reserve_guest_ro_view)
    await edit(cb, st_t.rearm_dialog(await call(services.reserve_peer_name), str(ro.get("at") or ""),
                                     tg=bool(await call(services.reserve_guest_rearm_tg_view))),
               rkb.confirm_rearm())
    await cb.answer()


@router.callback_query(RsvCB.filter(F.action == "rearm_yes"))
async def rearm_go(cb: CallbackQuery, services, **_):
    """«Да»: условия — заново и снятие факта одним шагом (второе нажатие слова гостю не даёт);
    `takeover{rearm}` — гостю по локальному каналу напрямую, а не через исполнителя действий: итог
    нужен здесь — слово не ушло или гость не ответил «пишу», и факт возвращается, а человек видит,
    что связи нет. Telegram (если основа его забирала) слушатель канала возвращает гостю по его
    ответу — после права записи; часть правок хвоста гостя заменена более поздними решениями второго
    сервера — всплывашка называет их число."""
    from awgbot.runtime.pairlink import guestctl
    srv = guestctl.server()
    if srv is None or not srv.connected():
        await cb.answer(st_t.REARM_NO_LINK, show_alert=True)
        return
    took = await call(services.reserve_guest_rearm_take)
    if took is None:
        await _render(cb, "rsv", services)
        await cb.answer(st_t.REARM_STALE, show_alert=True)
        return
    got = await srv.rearm(took["word"][1])                # слово — `takeover`: его шлёт слушатель канала
    if got is None:
        await call(services.reserve_guest_rearm_undo, took["ro"])
        await cb.answer(st_t.REARM_NO_LINK, show_alert=True)
        return
    await _render(cb, "rsv", services)
    if got.get("superseded"):
        # имя основы — как записано у пары: запасное слово имени второго сервера здесь — «резерв», а
        # второй стороной у резерва стоит основа; нет имени — словами, как в сводке
        name = str((await call(services.reserve_peer) or {}).get("name") or "")
        await cb.answer(ui.toast(st_t.rearm_done_superseded(int(got["superseded"]), name)), show_alert=True)
        return
    await cb.answer(st_t.REARM_DONE)


@router.callback_query(RsvCB.filter(F.action == "refresh"))
async def refresh(cb: CallbackQuery, services, **_):
    if not config.GUEST:
        await cb.answer()
        return
    await _render(cb, "rsv", services)
    await cb.answer()
