"""mail.py — «✉️ E-mail»: ящик и итог его входа, выход из паузы письмом, тест-письмо и отключение почты.

Проверка входа и тест-письмо ходят в сеть дольше, чем живёт ответ на нажатие: тогда «Выполняю…» отвечает вход, а исход
виден подсветкой строки «вход». Неудачная проверка — не отказ, а ответ: его слова — всплывашкой. Тест-письмо, которое не
ушло, — отказ на перечитанном разделе: это тоже итог проверки, строка «вход» его уже показывает. Ящика за это время не
стало — раздел перечитан, слов не нужно: он сам говорит, что ящик не подключён. Повтор проверки или письма безвреден —
диалога они не берут.

Отключение необратимо: вопрос слоем открывает свой диалог, «да» берёт его до вызова — второе касание устарело.

«↩️ Сам ящик» в слое ввода адреса пишет пустое слово ключа; код и так идёт на сам ящик (ключ пуст или назван им же —
так его пишет подключение ящика) — записи нет, всплывашка так и говорит.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from awgbot.agent.backups.model import CHANNEL
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import NO_BOX, RESUME_ADDRESS, RESUME_ON, SEND, Box, CheckMark, ResumeWhere
from awgbot.agent.settings.model import ADDRESS
from awgbot.agent.subscription.model import CODE_LEN, MAIL_POLL_S
from awgbot.bot import dialog, errors, outcome, screens, show
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import common
from awgbot.bot.keyboards.settings import mail as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.reads import batch_ok
from awgbot.bot.settings import section, values
from awgbot.bot.settings.values import Values
from awgbot.bot.store import Db, content
from awgbot.proto.errors import RemoteError
from awgbot.render.clock import Clock
from awgbot.render.settings import mail as words
from awgbot.render.settings import mailbox
from awgbot.render.settings import terms

SEC: Final = sections.MAIL
KIND: Final = sections.kind(SEC)
FORGET: Final = "mail_forget"            # вид диалога вопроса «отключить почту?»


@dataclass(frozen=True)
class Seen:
    box: Box | None
    mark: CheckMark
    where: ResumeWhere
    v: Values


def _mail(link: Link) -> Any:
    return link.of(mail_api.Api, "notify.mail")


async def _seen(link: Link) -> Seen:
    mail = _mail(link)
    box, mark, where, got = batch_ok(await link.batch(mail.box.call(), mail.last_check.call(), mail.resume_where.call(),
                                                      values.call(link, MAIL_POLL_S, CODE_LEN)), "")
    return Seen(box, mark, where, Values(got))


def _parts(s: Seen, gateways: bool, clock: Clock) -> screens.Parts:
    if s.box is None:
        page = terms.page(sections.path(), terms.MAIL, (), words.NOTE, lead=words.NONE, tail=kb.connect())
        return page, common.under(gateways)
    b, m = s.box, s.mark
    rows = [(mailbox.BOX, f"{terms.code(b.login)} · {kb.change()}"),
            (words.LOGIN, f"{words.entered(clock, m.state, m.at, str(m.said))} · {kb.check()}"),
            (words.IMAP, mailbox.server(b.imap_host, b.imap_port)), (words.SMTP, mailbox.server(b.smtp_host, b.smtp_port)),
            (words.RESUME, sections.switch(SEC, RESUME_ON, s.where.enabled))]
    if s.where.enabled:
        rows += [(words.ADDRESS, sections.value(SEC, RESUME_ADDRESS, s.where.address)),
                 (words.POLL, sections.picks(SEC, MAIL_POLL_S, words.every(s.v.num(MAIL_POLL_S)))),
                 (words.CODE, sections.picks(SEC, CODE_LEN, words.symbols(s.v.num(CODE_LEN))))]
    return terms.page(sections.path(), terms.MAIL, rows, words.NOTE, tail=kb.actions()), common.under(gateways)


def _address_ask(s: Seen, _clock: Clock) -> section.Blocks:
    return (*terms.ask(words.ADDRESS_ASK, terms.code(s.where.address), words.ADDRESS_HINT), kb.self_box())


section.declare(section.Section(
    SEC, KIND, _seen, _parts, dated=True,
    toggles=(section.Toggle(RESUME_ON, words.RESUME, words.RESUME_SAID),),
    fields=(section.word(RESUME_ADDRESS, words.ADDRESS, words.ADDRESS_LONG, _address_ask, {ADDRESS: mailbox.NOT_MAIL}),),
    picks=(section.Pick(MAIL_POLL_S, words.POLL, frozenset(str(n) for n in kb.POLLS), words.poll_said,
                        layer=lambda s, _clock: (*words.poll_ask(s.v.num(MAIL_POLL_S)), kb.polls())),
           section.Pick(CODE_LEN, words.CODE, frozenset(str(n) for n in kb.CODES), words.code_said,
                        layer=lambda s, _clock: (*words.code_ask(s.v.num(CODE_LEN)), kb.codes())))))


# ── свои нажатия ─────────────────────────────────────────────────────────────
async def on_probe(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    toast = fail = ""
    try:
        if callback_data.key == kb.CHECK:
            got = await _mail(link).check()
            toast = words.CHECKED if got.ok else words.check_failed(str(got.said), str(got.why))
        else:
            await _mail(link).send_test()
            toast = words.SENT
    except RemoteError as e:
        why = errors.why(e)
        if why == SEND and callback_data.key == kb.TEST:
            fail = words.test_failed(str(e.data.get("detail") or ""), str(e.data.get("check") or ""))
        elif why != NO_BOX:
            raise
    await state.clear()
    await outcome.done_here(cb, db, (KIND, 0), data, toast=toast, mark=words.LOGIN if toast or fail else "", fail=fail,
                            trace=terms.plain(toast), state=state, link=link)


async def on_forget(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await state.clear()
    await dialog.opened(state, FORGET)
    await show.over(cb, db, KIND, 0, (*words.forget_ask(), kb.forget_answers()), data, link=link, state=state)
    await cb.answer()


async def on_forget_yes(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    async with dialog.acting(state, FORGET):
        # копии на почту — в чат, пока ящик ещё есть: без него сверка файлов назвала бы настройку непринятой правкой
        if (await values.read(link, CHANNEL)).text(CHANNEL) == "email":
            await values.put(link, CHANNEL, "telegram")
        await _mail(link).forget()
    await state.clear()
    await outcome.done_here(cb, db, (KIND, 0), data, toast=words.FORGOTTEN, trace=words.FORGOTTEN, state=state, link=link)


async def on_self(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    """Кнопка слоя ввода: слой закрывается, приглашение снова экран — из служебных прочь, как у «Отмены»."""
    toast = words.SELF_ALREADY
    mail = _mail(link)
    box, where = batch_ok(await link.batch(mail.box.call(), mail.resume_where.call()), "")
    try:
        if box is not None and where.address.lower() != str(box.login).lower():
            await values.put(link, RESUME_ADDRESS, "")
            toast = words.SELF_DONE
    except RemoteError as e:
        said = section.refusal(e, {})
        if said is None:
            raise
        await errors.tell(cb, said)
        return
    await state.clear()
    await outcome.done_here(cb, db, (KIND, 0), data, toast=toast, mark=words.ADDRESS, trace=toast, state=state, link=link)
    _, place, mid = show.origin(cb)
    await db.run(content.remove, place.chat, mid)


def make_router() -> Router:
    router = Router(name="admin.settings.mail")
    mine = (F.sec == SEC) & (F.act == "do")
    router.callback_query(SetCB.filter(mine & F.key.in_({kb.CHECK, kb.TEST})))(on_probe)
    router.callback_query(SetCB.filter(mine & (F.key == kb.FORGET)))(on_forget)
    router.callback_query(SetCB.filter(mine & (F.key == kb.FORGET_YES)))(on_forget_yes)
    router.callback_query(SetCB.filter(mine & (F.key == kb.SELF)))(on_self)
    return router


__all__ = ["make_router"]
