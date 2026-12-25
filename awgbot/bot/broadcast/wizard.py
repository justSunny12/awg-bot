"""wizard.py — экраны объявления: отметки и черновик, под которым слоем стоит текущий шаг.

Шаги черновика: дни продления (только с продлением), текст с картинками, проверка. Данные ответы — таблицей над шагом, у
каждого «изменить»; какой шаг сейчас — из самого черновика (`forward`): первый неотвеченный, а отвечено всё —
проверка. «Отмена» любого шага ведёт к отметкам, черновик цел; бросают объявление оттуда — путём или панелью.

Проверка показывает объявление таким, каким его увидят: без картинок — здесь же, с картинками — альбомом, и живое меню
встаёт под ним новым сообщением. Прежний альбом и ввод человека уходят, когда новое уже показано. Черновик не годится
(длиннее предела — его меняет и картинка, добавленная после длинного текста; Telegram не принял показ — тот же текст
провалил бы и рассылку) — шаг текста с причиной, картинки и адресаты целы; присланное, которое не подошло, остаётся в
чате над шагом: из него человек и делает новое.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.people.model import Recipient
from awgbot.agent.subscription.model import DaysPlan, Sub
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import errors, paging, reads, screens, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.broadcast import memo
from awgbot.bot.keyboards import bar
from awgbot.bot.keyboards.broadcast import days as days_kb
from awgbot.bot.keyboards.broadcast import draft as kb
from awgbot.bot.keyboards.broadcast import targets as targets_kb
from awgbot.bot.keyboards.broadcast.terms import HERE
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.states import Broadcast
from awgbot.bot.store import Db, content, nav
from awgbot.bot.tg import pictures
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import days as days_words
from awgbot.render.broadcast import draft as words
from awgbot.render.broadcast import targets as targets_words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail as fail_line
from awgbot.render.textfmt.fit import Step

LONG: Final = "too long"               # отказ Telegram по длине — своим именем, прочее — разметка
_PATH: Final = (*bar.steps(ADMIN), Step(targets_words.NAME, HERE.pack()))

Got = Mapping[str, Any]
Event = CallbackQuery | Message


# ── экран отметок ────────────────────────────────────────────────────────────
async def _subs(link: Link, profiles: Sequence[Profile]) -> dict[int, Sub]:
    if not profiles:
        return {}
    return {int(s.profile): s for s in await memo.subscription(link).list([int(p.id) for p in profiles])}


async def targets(data: Got, got: Got, place: Place) -> screens.Parts | None:
    """(текст, панель) отметок по черновику; профилей нет — `None`. С продлением — только предъявившие приглашение;
    сроки читаются у страницы."""
    link, clock = data["link"], data["clock"]
    owners = await memo.owners(link)
    if not owners:
        return None
    ext, picked = memo.ext(got), set(memo.picked(got))
    shown = memo.active(owners) if ext else owners
    chunk, cur, total = paging.cut(shown, paging.page_of(place, targets_kb.SCREEN))
    subs = await _subs(link, chunk) if ext else {}

    def right(p: Profile) -> str:
        if ext:
            return targets_words.ends(clock, subs.get(int(p.id)))
        return "" if p.state == "active" else targets_words.PENDING
    rows = [(targets_kb.entry(int(p.id), str(p.name), int(p.id) in picked), right(p)) for p in chunk]
    every = bool(shown) and picked.issuperset(int(p.id) for p in shown)
    text = targets_words.page(_PATH, ext, targets_kb.ext(ext), rows, targets_kb.turns(cur, total),
                              targets_kb.actions(len(picked), every), (cur, total))
    under = bar.bar(ADMIN, "home", gateways=bool(data.get("gateways")), at_root=False)
    assert under is not None
    return text, under


# ── черновик и слои шагов ────────────────────────────────────────────────────
def _host(got: Got) -> str:
    said = words.content(bool(memo.text(got)), len(memo.photos(got)))
    return words.host((*_PATH, Step(words.NAME)), memo.names(got), memo.days(got), said,
                      kb.change("targets"), kb.change("days"), kb.change("text"))


def _at(got: Got, step: str) -> str:
    steps = ("days", "text", "check") if memo.ext(got) else ("text", "check")
    return words.step(steps.index(step) + 1, len(steps))


def _with(got: Got, fail: str, *layer: str) -> str:
    """Черновик со слоем; `fail` — почему присланное не подошло — над вопросом."""
    warn = (rich.para(fail_line(fail)),) if fail else ()
    return rich.layered(_host(got), *warn, *layer)


def text_step(got: Got, fail: str = "") -> str:
    ext = memo.ext(got)
    return _with(got, fail, *words.ask(_at(got, "text"), notice.limit(False, ext), notice.limit(True, ext),
                                       pictures.ALBUM_MAX), kb.cancel())


def number_step(got: Got, fail: str = "") -> str:
    return _with(got, fail, *days_words.number(_at(got, "days"), memo.DAYS_MAX), kb.cancel())


def days_step(got: Got, plan: Sequence[DaysPlan]) -> str:
    """`plan` — для показа, у кого продлевать нечего; начисление — одно действие при отправке."""
    never = {int(e.profile) for e in plan if e.unlimited}
    return _with(got, "", *days_words.pick(_at(got, "days"), [r for r in memo.names(got) if r[0] in never]), days_kb.days())


def _unfit(got: Got) -> str:
    """Почему черновик не отправить; годится — пусто."""
    photos = bool(memo.photos(got))
    limit = notice.limit(photos, memo.ext(got))
    length = int(got.get(memo.TEXT_LEN) or 0) if memo.text(got) else 0
    return words.too_long(length, limit, photos) if length > limit else ""


def announced(got: Got) -> str:
    """Объявление для глаз администратора: с продлением — шапка с масками, даты у каждого свои."""
    return notice.body(notice.HEADER_MASK, memo.text(got)) if memo.ext(got) else memo.text(got)


async def _check(data: Got, got: Got) -> str | None:
    """Проверка: кто получит, само объявление, новые сроки; адресатов нет — `None`."""
    link, ids, days = data["link"], [n for n, _ in memo.names(got)], memo.days(got)
    calls = [memo.people(link).recipients.call(ids, memo.ext(got))]
    if days:
        calls.append(memo.subscription(link).days_plan.call(ids, days))
    read = reads.batch_ok(await link.batch(*calls), NO_PROFILE)
    recipients: list[Recipient] = read[0]
    if not recipients:
        return None
    plan: list[DaysPlan] = read[1] if days else []
    reached = memo.reached(got, recipients)
    named = dict(reached)
    dropped = pictures.ALBUM_MAX if got.get(memo.DROPPED) else 0
    layer = words.check(data["clock"], _at(got, "check"), len(reached), len(recipients), announced(got),
                        above=bool(memo.photos(got)), empty=not memo.text(got), dropped=dropped, days=days,
                        plan=[((int(e.profile), named[int(e.profile)]), e) for e in plan if int(e.profile) in named])
    return _with(got, "", *layer, kb.send())


# ── показ ────────────────────────────────────────────────────────────────────
async def _put(event: Event, db: Db, html: str, markup: Any = None, *, below: bool = False) -> None:
    """Шаг на месте живого меню; `below` — новым сообщением внизу: выше него — альбом или присланное человеком."""
    if below:
        bot, place = _where(event)
        await show.send_menu_to(bot, db, place, html, markup)
    elif isinstance(event, CallbackQuery):
        await show.edit(event, db, html, markup)
    else:
        await show.show_parts(event, db, html, markup)


def _where(event: Event) -> tuple[Any, Place]:
    if isinstance(event, CallbackQuery):
        return show.origin(event)[:2]
    if event.bot is None:
        raise RuntimeError("message is not bound to a bot")
    return event.bot, Place.of(event)


async def swept(event: Event, db: Db, state: FSMContext) -> None:
    """Ввод человека и прежний альбом — прочь; живое меню остаётся."""
    bot, place = _where(event)
    await tidy.cleanup_content(bot, db, place, keep=await db.run(nav.live, place))
    await state.update_data({memo.ALBUM: []})


async def drop_album(cb: CallbackQuery, db: Db, state: FSMContext, got: Got) -> None:
    """Альбом проверки уходит вместе с ней: оставшийся в чате не отличить от разосланного."""
    ids = [int(i) for i in got.get(memo.ALBUM) or ()]
    if ids:
        bot, place = _where(cb)
        await tidy.delete_many(bot, place.chat, ids)
        for one in ids:
            await db.run(content.remove, place.chat, one)
        await state.update_data({memo.ALBUM: []})


async def refuse(event: Event, db: Db, got: Got, fail: str) -> None:
    """Шаг текста с причиной; после ввода — под присланным, которое остаётся до следующего показа."""
    await _put(event, db, text_step(got, fail), below=isinstance(event, Message))


async def nobody(event: Event, state: FSMContext, db: Db, data: Got, got: Got) -> None:
    """Адресатов не оказалось: отметки, черновик цел; нажатию — окном, вводу — слоем на них."""
    await state.set_state(Broadcast.targets)
    parts = await targets(data, got, _where(event)[1])
    if parts is not None and isinstance(event, CallbackQuery):
        await _put(event, db, *parts)
    else:
        await _put(event, db, rich.layered(_host(got) if parts is None else parts[0],
                                           rich.para(fail_line(notice.NOBODY)), kb.close()))
    await swept(event, db, state)
    if isinstance(event, CallbackQuery):
        await event.answer(fail_line(notice.NOBODY), show_alert=True)


async def forward(event: Event, state: FSMContext, db: Db, data: Got) -> None:
    """Следующий шаг после выбранных дней или присланного: текст, пока его нет, иначе проверка. Черновик закрыли или
    отправили, пока показ ждал хвост альбома, — ничего."""
    _, place = _where(event)
    async with memo.lock(place.chat):
        if await state.get_state() != Broadcast.text.state:
            return
        got = await state.get_data()
        photos = memo.photos(got)
        if not photos and not memo.text(got):
            await _put(event, db, text_step(got))
            await swept(event, db, state)
            return
        if why := _unfit(got):
            await refuse(event, db, got, why)
            return
        try:
            html = await _check(data, got)
        except Exception as e:                             # noqa: BLE001 — присланное уже в черновике: шаг жив, слова — на нём
            if isinstance(event, CallbackQuery):
                raise
            kind = errors.kind_of(e)
            errors.note(e, kind)
            await refuse(event, db, got, errors.said(kind))
            return
        if html is None:
            await nobody(event, state, db, data, got)
            return
        try:
            await _checked(event, state, db, got, html, photos)
        except TelegramBadRequest as e:
            await refuse(event, db, got, words.refused(LONG in str(e)))


async def onward(cb: CallbackQuery, state: FSMContext, db: Db, data: Got) -> None:
    """`forward` по нажатию: шаг не показался (отказ чтения) — стоит прежний, и его ввод и кнопки живы."""
    was = await state.get_state()
    await state.set_state(Broadcast.text)
    try:
        await forward(cb, state, db, data)
    except BaseException:
        await state.set_state(was)
        raise


async def _checked(event: Event, state: FSMContext, db: Db, got: Got, html: str, photos: list[str]) -> None:
    """Проверка на экране. Альбом, который уже стоит и тот же, второй раз не шлётся."""
    bot, place = _where(event)
    album = [int(i) for i in got.get(memo.ALBUM) or ()]
    if photos and not album:
        album = [m.message_id for m in await pictures.post(bot, place, photos, announced(got))]
        try:
            await _put(event, db, html, below=True)
            await swept(event, db, state)
        finally:                                           # не показалось меню — альбом уйдёт со следующей уборкой
            for one in album:
                await db.run(content.add, place, one)
    else:
        await _put(event, db, html)
        if not photos:
            await swept(event, db, state)
    await state.update_data({memo.ALBUM: album, memo.DROPPED: 0, memo.FRESH: True})


__all__ = ["announced", "days_step", "drop_album", "forward", "nobody", "number_step", "onward", "swept", "targets",
           "text_step"]
