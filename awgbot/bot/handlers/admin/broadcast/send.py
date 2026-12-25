"""send.py — «📢 Отправить»: начисление дней (с продлением), рассылка в общем темпе процесса и отчёт.

Кнопка берёт диалог черновика до первого чтения: второе нажатие, пока первое рассылает, видит диалог закрытым.
Отказ проверки (пусто, та же выборка только что) и отказ чтения или начисления возвращают диалог —
повтор нажатия идёт с тем же черновиком. Кусок пришёл после проверки — вместо отправки она показывается заново.
Рассылка — не действие агента: повтор доставки сообщения адресатам не
узнаёт, поэтому та же выборка не уходит второй раз чаще `COOLDOWN_S` (замок по выборке, а не общий: объявить одно и то
же двум разным наборам подряд — обычная работа).

Начисление — одно действие на всех и первым, под ключом нажатия: человек читает «продлена» — к этому моменту это уже
правда, а недоставка подарка не отменяет. Исход начисления неизвестен (`errors.unsure`) — не значит «не начислено»:
черновик закрыт, рассылки нет (её шапка могла бы оказаться неправдой), экран — главная, а повтор — новым черновиком, как
решит человек.

Куда писать — правилом доставки событий (`events/rcpt.places`): привязки, писавшие этому боту. Не узнать или некуда —
адресат в отчёте недоставленным. Отправка — через `tg/send` в едином темпе процесса: иначе 429 рассылки остановил бы
доставку уведомлений всем. Пауза Telegram дольше той, что `tg/send` ждёт на месте, — адресат уходит в конец рассылки,
там после своей паузы — один повтор; то же — со сбоем сети, со своим отступом: без повтора короткий обрыв записал бы
людей в «заблокировали бота». Запрос, на который ответа не было, мог и дойти: второе объявление человеку лучше, чем ни
одного (так же решает `tg.persist`). Канал лёг совсем (`DOWN_AFTER` отказов сети подряд) — остаток не ждёт по одному.

Живое меню сразу становится главной, а ход рассылки — своим сообщением под ней: оно же правится в отчёт, не правится —
отчёт приходит новым. Объявление остаётся в нём раскрываемой цитатой; с картинками след — альбом проверки выше. После
начисления рассылка доводится до отчёта при любом сбое: показ главной и хода не роняют обработчик, отчёт
шлётся с повторами. Ход с продлением говорит, что дни уже начислены: перезапуск бота посреди рассылки оставит в
чате его, и повтор начислил бы их снова.

Хвосты отчёта сверх названных поимённо — снимками («весь список»).
"""
from __future__ import annotations

import dataclasses
import logging
from collections import Counter
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Sequence

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.people.model import Recipient
from awgbot.agent.subscription.model import DaysAdded, DaysPlan
from awgbot.bot import dialog, errors, links, outcome, show
from awgbot.bot.broadcast import memo, wizard
from awgbot.bot.callbacks import BroadcastCB
from awgbot.bot.events import rcpt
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
from awgbot.render.textfmt.atoms import fail as fail_line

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


@dataclass(frozen=True)
class Delivery:
    """Кому доставлено хоть в один чат и у кого закрыты все: бот заблокирован или аккаунт удалён. Прочим не дошло —
    связи не было или адрес неизвестен."""
    done: set[int]
    dead: set[int]


async def deliver(bot: Bot, places: dict[int, tuple[Place, ...] | None], texts: dict[int, str],
                  photos: Sequence[str]) -> Delivery:
    """Разослать каждому участнику (`texts` — его текст) во все его чаты."""
    pace = tg_pace.of(bot)
    done: set[int] = set()
    refused: Counter[int] = Counter()                      # сколько чатов человека закрыто насовсем
    backoff = tg_pace.Backoff()
    late: list[tuple[float, int, Place]] = []              # (когда повторить, кому, куда)
    for due, who, place, sent in await _round(bot, pace, [(0.0, w, p) for w in texts for p in places.get(w) or ()],
                                              texts, photos, backoff):
        if sent is None or sent.outcome in ("later", "network"):
            late.append((due, who, place))
        else:
            _count(sent, who, done, refused)
    for _due, who, _place, sent in await _round(bot, pace, sorted(late, key=lambda x: x[0]), texts, photos, backoff):
        if sent is not None:
            _count(sent, who, done, refused)
    return Delivery(done, {w for w, n in refused.items() if w not in done and n == len(places.get(w) or ())})


def _count(sent: tg.Sent, who: int, done: set[int], refused: Counter[int]) -> None:
    if sent.done:
        done.add(who)
    elif sent.blocked:
        refused[who] += 1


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
    return words.tail(left, await db.run(snapshot.keep, bot, chat, title, rows, "", n=n, now=clock.now, tz=clock.tz))


async def _report(db: Db, bot: str, chat: int, clock: Clock, owners: list[Row], recipients: Sequence[Recipient],
                  sent: Delivery, trace: str, days: int | None, unlimited: list[Row]) -> str:
    async def missed(title: str, those: list[Recipient], skip: set[int]) -> tuple[words.Missed, set[int]]:
        own = {int(p) for r in those for p in r.owns} - skip
        got = words.Missed([row for row in owners if row[0] in own], sum(1 for r in those if not r.owns))
        more = await _tail(db, bot, chat, clock, title, words.missed_rows(got, bot), got.rest(), len(got.named) + got.guests)
        return dataclasses.replace(got, more=more), own
    owners_more = await _tail(db, bot, chat, clock, words.AUDIENCE_TITLE, words.owner_rows(owners, bot),
                              len(owners) - notice.NAMES_SHOWN, len(owners))
    failed = [r for r in recipients if int(r.participant) not in sent.done]
    # не дошло хоть одному владельцу профиля — профиль назван там, где повтор поможет, и только там
    lost, named = await missed(words.LOST_TITLE, [r for r in failed if int(r.participant) not in sent.dead], set())
    dead, _ = await missed(words.UNDELIVERED_TITLE, [r for r in failed if int(r.participant) in sent.dead], named)
    friends = days is None and any(not r.owns for r in recipients)
    return words.report(owners, friends, len(sent.done), dead, lost, trace, days=days, unlimited=unlimited,
                        owners_more=owners_more)


async def on_send(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    bot, place, _ = show.origin(cb)
    link, clock = data["link"], data["clock"]
    async with memo.lock(place.chat):                      # кусок или проверка в пути — сначала они
        got = await dialog.claim(state, memo.KIND)
    text, photos, picked, ext = memo.text(got), memo.photos(got), memo.picked(got), memo.ext(got)
    sel = tuple(sorted(picked))
    if not picked or not (text or photos):
        await state.clear()
        await errors.tell(cb, words.NOTHING)
        return
    if not got.get(memo.FRESH):
        # кусок пришёл после проверки: ушло бы то, чего человек в ней не видел
        await dialog.reopen(state, got, memo.KIND)
        await errors.tell(cb, words.CHANGED)
        memo.cancel_show(place.chat)
        await wizard.onward(cb, state, db, data)
        return
    if _cooling(sel, clock.now):
        await dialog.reopen(state, got, memo.KIND)
        await errors.tell(cb, words.COOLDOWN)
        return
    days = memo.days(got) if ext else None
    try:
        recipients: list[Recipient] = await memo.people(link).recipients(picked, ext)
        places = await rcpt.places(link, [int(r.participant) for r in recipients], bot.id) if recipients else {}
    except BaseException:                                  # чтения: не исполнено ничего — черновик жив
        await dialog.reopen(state, got, memo.KIND)
        raise
    if not recipients:
        await dialog.reopen(state, got, memo.KIND)
        await wizard.nobody(cb, state, db, data, got)
        return
    added: DaysAdded | None = None
    try:
        if days is not None:
            added = await memo.subscription(link).days_add(picked, days)
    except RemoteError as e:
        unsure = errors.unsure(e)
        if unsure is None:
            await dialog.reopen(state, got, memo.KIND)
            raise
        errors.note(e, unsure)
        # начислено или нет — неизвестно: рассылки нет, черновик закрыт, экран — главная заново
        await wizard.swept(cb, db, state)
        await state.clear()
        await outcome.done_here(cb, db, ("main", 0), data, fail=words.UNSURE, trace=fail_line(words.UNSURE), state=state)
        return
    _last[sel] = clock.now
    await _calm(_leave(cb, state, db, data, got))
    trace = "" if photos else words.kept(wizard.announced(got))
    pace = tg_pace.of(bot)
    going = await tg.send(bot, place, words.sending(days, trace), None, silent=False, pace=pace)
    plan = added.plan if added is not None else []
    sent = await deliver(bot, places, _texts(recipients, text, clock, days, plan), photos)
    owners = memo.reached(got, recipients)
    name = dict(owners)
    unlimited = [(int(e.profile), name[int(e.profile)]) for e in plan if e.unlimited and int(e.profile) in name]
    report = await _report(db, links.bot_name(data.get("port")), place.chat, clock, owners, recipients, sent, trace, days,
                           unlimited)
    if going.message is None or not (await tg.edit(bot, place.chat, going.message, report, hide_only(), pace=pace)).done:
        await tg.persist(bot, place, report, hide_only(), pace=pace)


async def _leave(cb: CallbackQuery, state: FSMContext, db: Db, data: dict[str, Any], got: Mapping[str, Any]) -> None:
    """Черновик закрыт, живое меню — главная; альбом проверки остаётся следом."""
    chat = show.origin(cb)[1].chat
    for one in got.get(memo.ALBUM) or ():
        await db.run(content.remove, chat, int(one))
    await wizard.swept(cb, db, state)
    await state.clear()
    await outcome.done_here(cb, db, ("main", 0), data, toast=words.SENDING_TOAST, trace=words.SENDING_TOAST, state=state)


async def _calm(step: Awaitable[None]) -> None:
    """Шаг показа после начисления: сбой — строкой журнала, рассылка и отчёт идут дальше."""
    try:
        await step
    except Exception as e:                                 # noqa: BLE001 — дни начислены, отчёт важнее вида
        log.warning("объявление: показ главной не удался (%s)", type(e).__name__)


def make_router() -> Router:
    router = Router(name="admin.broadcast.send")
    router.callback_query(BroadcastCB.filter(F.action == "send"))(on_send)
    return router


__all__ = ["COOLDOWN_S", "Delivery", "deliver", "make_router"]
