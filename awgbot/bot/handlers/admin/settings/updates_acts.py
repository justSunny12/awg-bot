"""updates_acts.py — действия обновления парка: начать ход к показанному выпуску, повторить ход, повторить один шлюз,
не уведомлять о выпусках, «В меню» с итога.

Начало: нажатие отвечено сразу (перед ходом агент ходит на GitHub), под меню — сообщение «запускаю» со «Скрыть»; оно и
становится живым сообщением хода (`bot/live.py`, ключ `fleet:<ход>`). Ожидание ставится до вызова: строка начала хода
выпускается раньше ответа и ложится в то же сообщение. Отказ — словами в том же сообщении: окно пришло бы позже срока
ответа на нажатие. Ответа не дождались — исход неизвестен, ожидание не снимается, «не вышло» не говорится. Выпуск
несёт сама кнопка: начать можно только тот, что человек видел; кнопка без выпуска — устаревшая.

Повтор: тот же путь, но агент отвечает сразу, и ответ на нажатие ждёт его — «повторять ход нечего» говорится окном
на экране. Сообщение «запускаю» заводится и здесь до вызова — иначе строка начала хода, обогнав ответ, легла бы
отдельным сообщением, а ответ завёл бы второе; ход не начат — сообщение уходит само.

Ход начат — меню из чата уходит, если человек за это время ничего не нажал и не написал: пока парк обновляется, оно
повторяло бы сообщение хода, а с перезапуском бота замолчало бы; новое открывает «В меню» на итоге. У нажатого сообщения
(итог прошлого хода, уведомление) гаснут кнопки исполненного действия. Ход не начат — меню на месте. Второе касание
того же сообщения, пока первое идёт, второго хода и второго сообщения не заводит.

Повтор шлюза и «не уведомлять» — кнопки уведомления: удалось — у него уходит нажатая кнопка, прочие остаются.
«В меню» на итоге — главная новым меню, а итог уходит: прочитан; у прочих итогов чата уходит их «В меню».
«Отмена» вопроса прежних выпусков (`upd:cancel`) здесь не разбирается: вопроса нет, кнопка устаревшая.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import NOT_READY
from awgbot.bot import dialog, errors, live, outcome, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import NoteCB, SetCB, UpdateCB
from awgbot.bot.fleet import running
from awgbot.bot.keyboards.common import hide_only, kept
from awgbot.bot.keyboards.settings import fleet
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.store import Db, nav
from awgbot.bot.tg import answers
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import send as tg
from awgbot.proto.errors import RemoteError
from awgbot.render import hosts as host_words
from awgbot.render.gateways import terms as gw_words
from awgbot.render.settings import updates_acts as words
from awgbot.render.textfmt.atoms import fail, toast_cap
from awgbot.render.textfmt.base import _e

SCREEN: Final = (kb.kind(kb.UPDATES), 0)

# действие хода: номер хода; `None` — ход не начат (повторять было нечего)
Start = Callable[[], Awaitable[str | None]]


def _api(link: Link) -> Any:
    return link.of(updates_api.Api, "updates")


def _refused(e: RemoteError) -> str:
    said = words.refused(e.name, e.data.get("why"))
    if said is not None:
        return fail(said)
    kind = errors.unsure(e) or errors.kind_of(e)
    errors.note(e, kind)
    return errors.line(kind)


async def _not_ready(link: Link, e: RemoteError, tag: str) -> str | None:
    """Не все шлюзы в строю: кто и чем мешает — именами; имён не прочитать или отказ не об этом — `None`."""
    found = e.data.get("gateways")
    if e.data.get("why") != NOT_READY or not isinstance(found, list):
        return None
    try:
        names = {int(s.id): str(s.name) for s in await link.of(slots_api.Api, "slots").list()}
    except RemoteError as lost:
        errors.note(lost, errors.kind_of(lost))
        return None
    who = [host_words.obstacle(_e(gw_words.name(int(g["slot"]), names[int(g["slot"])])), str(g["why"]), str(g["version"]))
           for g in found if int(g["slot"]) in names]
    return "\n".join(host_words.not_ready(tag, who)) if who else None


def _without(cb: CallbackQuery) -> InlineKeyboardMarkup | None:
    """Кнопки нажатого сообщения без нажатой."""
    return kept(getattr(cb.message, "reply_markup", None), lambda b: b.callback_data != cb.data)


async def _shown(cb: CallbackQuery, db: Db, state: FSMContext, ctx: dict[str, Any], anew: bool, toast: str = "") -> None:
    """Экран раздела после исхода: из сообщения — новым меню, из живого меню — на месте, если человек не ушёл."""
    if not anew and not answers.latest(cb):
        await cb.answer(toast or None)
        return
    await state.clear()
    done = outcome.done_anew if anew else outcome.done_here
    await done(cb, db, SCREEN, ctx, toast=toast, state=state)


async def _under_way(cb: CallbackQuery, db: Db, state: FSMContext, anew: bool) -> None:
    """Ход начат: в чате остаётся его сообщение, живого меню нет."""
    if anew:
        await outcome.spent(cb)
    if not answers.latest(cb):
        return
    await state.clear()
    bot, place, _ = show.origin(cb)
    menu = await db.run(nav.live, place)
    if menu is not None:
        await show.leave(bot, db, place, menu)
        await tidy.forget_nav_if(db, place, menu)


async def _launch(cb: CallbackQuery, state: FSMContext, db: Db, ctx: dict[str, Any], start: Start, *, early: bool,
                  tag: str = "") -> None:
    bot, place, mid = show.origin(cb)
    anew = await db.run(nav.live, place) != mid
    if early:
        await cb.answer()
    pace = tg_pace.of(bot)
    # «Скрыть» — сразу: после перезапуска бота посреди хода исход придёт уведомлением, а это сообщение осталось бы навсегда
    note = (await tg.send(bot, place, words.STARTING, hide_only(), silent=True, pace=pace)).message
    if note is not None:
        live.expect(db, place.chat, note, running.PREFIX)
    try:
        run = await start()
    except RemoteError as e:
        if errors.unsure(e) is None and not live.cancel(db, place.chat, running.PREFIX):
            note = None                                   # в него легла строка хода, начатого другим администратором
        text = await _not_ready(ctx["link"], e, tag) or _refused(e)
        if not early:
            await cb.answer()
        await tg.settle(bot, place, note, text, hide_only(), pace=pace)
        return
    if run is None:
        free = live.cancel(db, place.chat, running.PREFIX)
        if note is not None and free:
            await tidy.delete_many(bot, place.chat, [note])
        await _shown(cb, db, state, ctx, anew, words.AGAIN)
        return
    if note is not None:
        await live.bind(db, running.key(str(run)), place.chat, note, at=live.moment(ctx))
    if not early:
        await cb.answer()
    await _under_way(cb, db, state, anew)


async def _pressed(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, data: dict[str, Any], start: Start, *,
                   early: bool, tag: str = "") -> None:
    try:
        async with dialog.pressing(state, show.origin(cb)[2]):
            await _launch(cb, state, db, dict(data, link=link), start, early=early, tag=tag)
    except dialog.Taken:
        await cb.answer(toast_cap(words.RUNNING), show_alert=True)


async def on_begin(cb: CallbackQuery, callback_data: UpdateCB, state: FSMContext, db: Db, link: Link,
                   **data: Any) -> None:
    async def start() -> str | None:
        return str(await _api(link).fleet_start(callback_data.tag))
    await _pressed(cb, state, db, link, data, start, early=True, tag=callback_data.tag)


async def on_retry(cb: CallbackQuery, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    async def start() -> str | None:
        run = await _api(link).fleet_retry()
        return None if run is None else str(run)
    await _pressed(cb, state, db, link, data, start, early=False)


async def on_gateway(cb: CallbackQuery, callback_data: NoteCB, link: Link, **_: Any) -> None:
    try:
        await _api(link).fleet_gw_retry(callback_data.ref)
    except RemoteError as e:
        said = words.gateway_refused(e.name, e.data.get("why"))
        if said is None:
            raise
        await cb.answer(toast_cap(said), show_alert=True)
        return
    bot, place, mid = show.origin(cb)
    await show.dim(bot, place.chat, mid, _without(cb))
    await cb.answer(words.GW_AGAIN)


async def on_mute(cb: CallbackQuery, link: Link, **_: Any) -> None:
    await _api(link).mute(True)
    bot, place, mid = show.origin(cb)
    await show.dim(bot, place.chat, mid, _without(cb))
    await cb.answer(words.MUTED)


async def on_menu(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    bot, place, mid = show.origin(cb)
    await state.clear()
    # «В меню» живой остаётся одна: нажатая уже ведёт в меню, у прочих итогов чата она снимается
    await live.reports(bot, db, place.chat, mid, at="", pace=tg_pace.of(bot), remember=False)
    await outcome.done_anew(cb, db, ("main", 0), data, state=state)
    if await db.run(nav.live, place) not in (None, mid):         # меню открылось — итог прочитан
        await show.drop(bot, db, place.chat, mid)


def make_router() -> Router:
    router = Router(name="admin.settings.updates_acts")
    router.callback_query(UpdateCB.filter((F.action == fleet.BEGIN) & (F.tag != "")))(on_begin)
    router.callback_query(UpdateCB.filter(F.action == fleet.RETRY))(on_retry)
    router.callback_query(SetCB.filter((F.sec == kb.UPDATES) & (F.act == "do") & (F.key == fleet.RETRY)))(on_retry)
    router.callback_query(NoteCB.filter(F.kind == fleet.GW_RETRY))(on_gateway)
    router.callback_query(UpdateCB.filter(F.action == fleet.MUTE))(on_mute)
    router.callback_query(UpdateCB.filter(F.action == fleet.MENU))(on_menu)
    return router


__all__ = ["SCREEN", "make_router"]
