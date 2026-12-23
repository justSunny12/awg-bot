"""send.py — «📢 Отправить»: начисление дней (с продлением), рассылка в общем темпе процесса и отчёт.

Кнопка берёт диалог черновика до первого ожидания: второе нажатие, пока первое рассылает, видит диалог закрытым.
Отказ проверки (пусто, длиннее предела, та же выборка только что) и отказ чтения или начисления возвращают диалог —
повтор нажатия идёт с тем же черновиком. Рассылка — не действие агента: повтор доставки сообщения адресатам не
узнаёт, поэтому та же выборка не уходит второй раз чаще `COOLDOWN_S` (замок по выборке, а не общий: объявить одно и то
же двум разным наборам подряд — обычная работа).

Начисление — одно действие на всех и первым, под ключом нажатия: человек читает «продлена» — к этому моменту это уже
правда, а недоставка подарка не отменяет. Исход начисления неизвестен (`errors.unsure`) — не значит «не начислено»:
черновик закрыт, рассылки нет (её
шапка могла бы оказаться неправдой), экран — главная, а повтор — новым черновиком, как решит человек.

Куда писать — правилом доставки событий (`events/rcpt.places`): привязки, писавшие этому боту. Не узнать или некуда —
адресат в отчёте недоставленным. Отправка — через `tg/send` в едином темпе процесса: иначе 429 рассылки остановил бы
доставку уведомлений всем. Пауза Telegram дольше той, что `tg/send` ждёт на месте, — адресат уходит в конец рассылки,
там после своей паузы — один повтор; то же — со сбоем сети, со своим отступом: без повтора короткий обрыв записал бы
людей в «заблокировали бота». Запрос, на который ответа не было, мог и дойти: второе объявление человеку лучше, чем ни
одного (так же решает `tg.persist`). Канал лёг совсем (`DOWN_AFTER` отказов сети подряд) — остаток не ждёт по одному.

После начисления рассылка доводится до отчёта при любом сбое: правка «Рассылаю…» и главная не роняют обработчик, отчёт
шлётся с повторами. «Рассылаю…» с продлением говорит, что дни уже начислены: перезапуск бота посреди рассылки оставит в
чате её, и повтор начислил бы их снова.

Отчёт — только факт доставки: без картинок превью становится чистым текстом объявления (след), отчёт — следующим
сообщением; с картинками след — альбом-превью, отчётом становится блок подтверждения. Главная — следующим сообщением.
Хвосты отчёта сверх названных поимённо — снимками («весь список»), ссылки — с меткой «-n».
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable
from datetime import datetime
from typing import Any, Final, Sequence

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.people.model import Recipient
from awgbot.agent.subscription.model import DaysAdded, DaysPlan
from awgbot.bot import dialog, errors, links, show
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.events import rcpt
from awgbot.bot.handlers.admin.broadcast import common
from awgbot.bot.keyboards.common import hide_kept, hide_only
from awgbot.bot.lists import snapshot
from awgbot.bot.place import Place
from awgbot.bot.store import Db, content
from awgbot.bot.tg import pace as tg_pace
from awgbot.bot.tg import send as tg
from awgbot.proto.errors import RemoteError
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import send as words
from awgbot.render.broadcast.announcement import Row
from awgbot.render.clock import Clock

log = logging.getLogger("awgbot.bot.broadcast")

COOLDOWN_S: Final = 30
DOWN_AFTER: Final = 3                  # отказов сети подряд — Telegram недоступен, а не один чат
_last: dict[tuple[int, ...], datetime] = {}            # выборка → когда уходила


def _cooling(sel: tuple[int, ...], now: datetime) -> bool:
    at = _last.get(sel)
    return at is not None and 0 <= (now - at).total_seconds() < COOLDOWN_S


async def _one(bot: Bot, place: Place, text: str, photos: Sequence[str], pace: tg_pace.Pace) -> tg.Sent:
    if photos:
        return await tg.photos(bot, place, photos, text, silent=False, pace=pace)
    return await tg.send(bot, place, text, hide_kept(), silent=False, pace=pace)


async def deliver(bot: Bot, places: dict[int, tuple[Place, ...] | None], texts: dict[int, str],
                  photos: Sequence[str]) -> set[int]:
    """Разослать каждому участнику (`texts` — его текст) во все его чаты; ответ — кому доставлено хоть в один."""
    pace = tg_pace.of(bot)
    done: set[int] = set()
    backoff = tg_pace.Backoff()
    late: list[tuple[float, int, Place]] = []              # (когда повторить, кому, куда)
    for due, who, place, sent in await _round(bot, pace, [(0.0, w, p) for w in texts for p in places.get(w) or ()],
                                              texts, photos, backoff):
        if sent is None or sent.outcome in ("later", "network"):
            late.append((due, who, place))
        elif sent.done:
            done.add(who)
    for _due, who, _place, sent in await _round(bot, pace, sorted(late, key=lambda x: x[0]), texts, photos, backoff):
        if sent is not None and sent.done:
            done.add(who)
    return done


async def _round(bot: Bot, pace: tg_pace.Pace, queue: Sequence[tuple[float, int, Place]], texts: dict[int, str],
                 photos: Sequence[str], backoff: tg_pace.Backoff) -> list[tuple[float, int, Place, tg.Sent | None]]:
    """Один проход по адресатам, каждому — не раньше его срока; ответ — исход и срок повтора. Сеть отказала
    `DOWN_AFTER` раз подряд — остаток прохода без запросов (`None`), срок повтора — общий."""
    out: list[tuple[float, int, Place, tg.Sent | None]] = []
    row, again = 0, 0.0
    for due, who, place in queue:
        if row >= DOWN_AFTER:
            out.append((again, who, place, None))
            continue
        if due > pace.clock():
            await pace.sleep(due - pace.clock())
        sent = await _one(bot, place, texts[who], photos, pace)
        row = row + 1 if sent.outcome == "network" else 0
        again = pace.clock() + backoff.after(sent)
        out.append((again, who, place, sent))
    return out


def _texts(recipients: Sequence[Recipient], text: str, clock: Clock, days: int | None,
           plan: Sequence[DaysPlan]) -> dict[int, str]:
    """Текст каждому: с продлением — шапка с датами его профиля (первого из отмеченных, что продлён)."""
    if days is None:
        return {int(r.participant): text for r in recipients}
    by = {int(e.profile): e for e in plan}
    out: dict[int, str] = {}
    for r in recipients:
        entry = next((by[int(p)] for p in r.owns if int(p) in by and not by[int(p)].unlimited), None)
        out[int(r.participant)] = notice.body(notice.header(clock, days, entry), text)
    return out


async def _tail(db: Db, bot: str, chat: int, clock: Clock, title: str, rows: list[str], left: int, n: int) -> str:
    if left <= 0:
        return ""
    param = await db.run(snapshot.keep, bot, chat, title, rows, "", n=n, now=clock.now, tz=clock.tz)
    return words.tail(left, bot, param)


async def _report(db: Db, bot: str, chat: int, clock: Clock, owners: list[Row], recipients: Sequence[Recipient],
                  done: set[int], days: int | None, unlimited: list[Row]) -> str:
    name = dict(owners)
    failed = [r for r in recipients if int(r.participant) not in done]
    failed_own = {int(p) for r in failed for p in r.owns}
    named = [(i, name[i]) for i, _ in owners if i in failed_own]
    guests = sum(1 for r in failed if not r.owns)
    friends = days is None and any(not r.owns for r in recipients)
    owners_more = await _tail(db, bot, chat, clock, words.AUDIENCE_TITLE, words.owner_rows(owners, bot),
                              len(owners) - notice.NAMES_SHOWN, len(owners))
    failed_more = await _tail(db, bot, chat, clock, words.UNDELIVERED_TITLE, words.failed_rows(named, guests, bot),
                              words.rest(named, guests), len(named) + guests)
    return links.mark_new(words.report(owners, friends, len(done), named, guests, bot, days=days, unlimited=unlimited,
                                       owners_more=owners_more, failed_more=failed_more))


async def on_send(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    bot, place, mid = show.origin(cb)
    common.cancel_render(place.chat)
    link, clock = data["link"], data["clock"]
    got = await dialog.claim(state, common.KIND)
    text, photos = str(got.get(common.TEXT) or ""), [str(p) for p in got.get(common.PHOTOS) or ()]
    picked, ext = common.picked(got), bool(got.get(common.EXT))
    if not picked or (not text and not photos):
        await state.clear()
        await cb.answer(words.NOTHING, show_alert=True)
        return
    if not got.get(common.FRESH):
        # кусок пришёл после превью: ушло бы то, чего человек в превью не видел
        await dialog.reopen(state, got, common.KIND)
        await cb.answer(words.CHANGED, show_alert=True)
        return
    limit = notice.limit(bool(photos), ext)
    length = int(got.get(common.TEXT_LEN) or 0) if text else 0
    sel = tuple(sorted(picked))
    if length > limit or _cooling(sel, clock.now):
        await dialog.reopen(state, got, common.KIND)
        said = words.too_long(length, limit) if length > limit else words.COOLDOWN
        await cb.answer(said, show_alert=True)
        return
    days = int(got.get(common.DAYS) or 0) if ext else None
    try:
        recipients: list[Recipient] = await common.people(link).recipients(picked, ext)
        owners = common.rows(common.chosen(await common.owners(link), picked))
        places = await rcpt.places(link, [int(r.participant) for r in recipients], bot.id) if recipients else {}
    except BaseException:                                  # чтения: не исполнено ничего — черновик жив
        await dialog.reopen(state, got, common.KIND)
        raise
    added: DaysAdded | None = None
    try:
        if recipients and days is not None:
            added = await common.subscription(link).days_add(picked, days)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is None:
            await dialog.reopen(state, got, common.KIND)
            raise
        errors.note(e, unsure)
        # начислено или нет — неизвестно: рассылки нет, черновик закрыт, экран — главная заново
        await state.clear()
        await show.cleanup_content(bot, db, place, keep=mid)
        await cb.answer()
        shown = await common.main(data, place, db=db)
        if shown is not None:
            await show.edit_nav(cb, db, *shown, note=words.UNSURE)
        else:
            await show.edit(cb, db, words.UNSURE, None)
        return
    await state.clear()
    await cb.answer(words.SENDING_TOAST)
    for one in got.get(common.ALBUM) or ():
        await db.run(content.remove, place.chat, int(one))
    await show.cleanup_content(bot, db, place, keep=mid)
    if not recipients:
        await show.edit(cb, db, notice.NOBODY, None)
        await _main(cb, db, data, place, mid)
        return
    _last[sel] = clock.now
    await _calm(show.edit(cb, db, words.sending(days), None))
    plan = added.plan if added is not None else []
    done = await deliver(bot, places, _texts(recipients, text, clock, days, plan), photos)
    name = dict(owners)
    unlimited = [(int(e.profile), name[int(e.profile)]) for e in plan if e.unlimited and int(e.profile) in name]
    report = await _report(db, links.bot_name(data.get("port")), place.chat, clock, owners, recipients, done, days,
                           unlimited)
    if not photos:
        await _calm(show.edit(cb, db, notice.body(notice.HEADER_MASK, text) if ext else text, None))
    elif await _calm(show.edit(cb, db, report, hide_only())):
        report = ""
    if report:
        await tg.persist(bot, place, report, hide_only(), pace=tg_pace.of(bot))
    await _calm(_main(cb, db, data, place, mid))


async def _calm(step: Awaitable[None]) -> bool:
    """Шаг показа после начисления: сбой — строкой журнала, рассылка и отчёт идут дальше."""
    try:
        await step
        return True
    except Exception as e:                                 # noqa: BLE001 — дни начислены, отчёт важнее вида
        log.warning("объявление: показ хода не удался (%s)", type(e).__name__)
        return False


async def _main(cb: CallbackQuery, db: Db, data: dict[str, Any], place: Place, mid: int) -> None:
    """Главная — следующим сообщением: нажатое уже след и гасить его второй раз незачем."""
    shown = await common.main(data, place, db=db)
    if shown is not None and isinstance(cb.message, Message):
        await show.send_menu(cb.message, db, *shown, keep=mid)


def make_router() -> Router:
    router = Router(name="admin.broadcast.send")
    router.callback_query(BroadcastCB.filter(F.action == "send"))(on_send)
    return router


__all__ = ["COOLDOWN_S", "deliver", "make_router"]
