"""mailsetup.py — мастер почтового ящика: адрес → (IMAP → SMTP, если провайдер незнаком) → пароль слоями над черновиком,
затем проверка входа и запись ящика.

Черновик, порядок вопросов и память ответов — `bot/settings/mailsetup`. Мастер — диалог: «изменить» закрытого мастера —
устаревшая. Начинают его «E-mail» и вопросы «подключить ящик?» тех, кому ящик нужен: кнопка несёт раздел, а «Отмена» и
исход ведут туда же (кнопки прежних сообщений раздела не несут — «E-mail»). Повтор адреса или сервера отвечает на тот же
вопрос тем же.

Пароль: сообщение с ним удаляется первым делом, и негодное тоже; в данные диалога, журнал и показ он не попадает.
Проверка ходит в сеть до ~20 с; на это время приглашение остаётся как есть («Отмена» посреди проверки не остановила бы
запись), а в шапке чата стоит «печатает…» (`tg/typing.py`). Проверку и запись берёт диалог: второе сообщение,
пришедшее во время проверки, уходит мимо — двух проверок нет. Вход не прошёл — ничего не записано, ввод пароля жив, причина над подсказкой. Прошёл — ящик записан, и
только тогда второе, ради чего начинали: аварии на e-mail или копии на e-mail. Оно не вышло — ящик всё равно подключён, и
слой говорит обе вещи. Исход проверки или записи неизвестен — слов «не прошёл» нет: приглашение на месте, отказ
говорит вход.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from awgbot.agent.backups.model import CHANNEL
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import FALLBACK, Checked
from awgbot.agent.settings.model import Setting
from awgbot.bot import dialog, errors, show, tidy
from awgbot.bot.agent import Link
from awgbot.bot.callbacks import SetCB
from awgbot.bot.keyboards.settings import mailbox as mailbox_kb
from awgbot.bot.keyboards.settings import mailsetup as kb
from awgbot.bot.keyboards.settings import terms as sections
from awgbot.bot.settings import mailsetup as wizard
from awgbot.bot.settings import section, values
from awgbot.bot.states import EmailSetup
from awgbot.bot.store import Db
from awgbot.bot.tg.typing import typing
from awgbot.proto.errors import RemoteError
from awgbot.render.settings import mailbox as mailbox_words
from awgbot.render.settings import mailsetup as words
from awgbot.render.settings import terms

# второе, ради чего начинали: ключ, слово и слова, когда оно не вышло
Then = tuple[Setting[Any], str, Callable[[str, bool], str]]
THEN: Final[dict[str, Then]] = {sections.NOTIFY: (FALLBACK, "true", words.alerts_off),
                               sections.BACKUPS: (CHANNEL, "email", words.copies_off)}
# строка, которую подсветить в разделе-исходе
MARKS: Final = {sections.MAIL: mailbox_words.BOX, sections.NOTIFY: terms.ALERTS_MAIL,
                sections.BACKUPS: terms.COPIES_WHERE}
BAD_SERVER: Final = {kb.IMAP: words.NOT_SERVER_IMAP, kb.SMTP: words.NOT_SERVER_SMTP}


class _Out(Exception):
    """Вход не прошёл: диалог возвращается живым, как при отказе."""

    def __init__(self, got: Checked) -> None:
        super().__init__()
        self.got = got


def _mail(link: Link) -> Any:
    return link.of(mail_api.Api, "notify.mail")


# ── вход и «изменить» ────────────────────────────────────────────────────────
async def on_setup(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    box = await _mail(link).box()
    got = {wizard.BACK: wizard.origin(callback_data.val), wizard.NOW: str(box.login) if box is not None else ""}
    await state.clear()                 # после чтения: отказ не закрывает открытый ввод, мастер же не открылся
    await dialog.opened(state, wizard.KIND)
    await state.update_data(got)
    await state.set_state(wizard.STATES[kb.ADDRESS])
    await show.ask_over(cb, db, state, wizard.ask(got, kb.ADDRESS), wizard.kind(got), 0, data, wizard.host(got))
    await cb.answer()


async def on_redo(cb: CallbackQuery, callback_data: SetCB, state: FSMContext, db: Db, **data: Any) -> None:
    got = await dialog.alive(state, wizard.KIND)
    at = callback_data.val
    await state.update_data({wizard.WAIT: None})            # сервер, ждавший порта, уже не ответ
    await state.set_state(wizard.STATES[at])
    await show.ask_over(cb, db, state, wizard.ask(got, at), wizard.kind(got), 0, data, wizard.host(got))
    await cb.answer()


# ── ответы ───────────────────────────────────────────────────────────────────
async def _again(message: Message, state: FSMContext, db: Db, link: Link, got: wizard.Got, at: str, why: str,
                 data: dict[str, Any]) -> None:
    """Тот же вопрос с причиной над подсказкой: ввод жив."""
    await show.back_to_context(message, db, got, fail=why, again=wizard.ask(got, at), state=state, host=wizard.host(got),
                               link=link, **data)


async def _next(message: Message, state: FSMContext, db: Db, got: wizard.Got, changes: dict[str, Any], data: dict[str, Any],
                to: str = "") -> None:
    """Ответ принят: в память, и следующий вопрос — `to` или первый неотвеченный."""
    got = {**got, **changes}
    to = to or wizard.step(got)
    await state.update_data(changes)
    await state.set_state(wizard.STATES[to])
    await show.ask_typed(message, db, wizard.kind(got), 0, wizard.ask(got, to), data, host=wizard.host(got))


async def on_address(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    got = await dialog.alive(state, wizard.KIND)
    await show.keep_input(db, message)
    address = wizard.address((message.text or "").strip())
    if address is None:
        await _again(message, state, db, link, got, kb.ADDRESS, mailbox_words.NOT_MAIL, data)
        return
    provider = await _mail(link).provider(address)
    await _next(message, state, db, got, wizard.addressed(address, provider), data)


async def _server(message: Message, state: FSMContext, db: Db, link: Link, at: str, data: dict[str, Any]) -> None:
    got = await dialog.alive(state, wizard.KIND)
    await show.keep_input(db, message)
    parsed = wizard.server((message.text or "").strip())
    if parsed is None:
        await _again(message, state, db, link, got, at, BAD_SERVER[at], data)
        return
    name, port = parsed
    if port is None:
        await _next(message, state, db, got, {wizard.WAIT: name}, data, wizard.PORT_OF[at])
        return
    await _next(message, state, db, got, {wizard.SERVER_OF[at]: [name, port], wizard.WAIT: None}, data)


async def _port(message: Message, state: FSMContext, db: Db, link: Link, at: str, data: dict[str, Any]) -> None:
    got = await dialog.alive(state, wizard.KIND)
    await show.keep_input(db, message)
    port = wizard.port((message.text or "").strip())
    if port is None:
        await _again(message, state, db, link, got, at, words.NOT_PORT, data)
        return
    name = got.get(wizard.WAIT)
    assert name                         # вопрос порта задают только после голого имени сервера
    await _next(message, state, db, got, {wizard.SERVER_OF[at]: [str(name), port], wizard.WAIT: None}, data)


async def on_imap(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await _server(message, state, db, link, kb.IMAP, data)


async def on_imap_port(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await _port(message, state, db, link, kb.IMAP_PORT, data)


async def on_smtp(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await _server(message, state, db, link, kb.SMTP, data)


async def on_smtp_port(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await _port(message, state, db, link, kb.SMTP_PORT, data)


# ── пароль: проверка и запись ────────────────────────────────────────────────
async def _then(link: Link, back: str) -> str:
    """Второе, ради чего начинали; не вышло — слова обеих вещей: ящик уже подключён, и отказ не уходит входу, чьё «не
    выполнено» было бы неправдой."""
    then = THEN.get(back)
    if then is None:
        return ""
    setting, word, said = then
    try:
        await values.put(link, setting, word)
    except RemoteError as e:
        unsure = errors.unsure(e)
        reason = section.refusal(e, {})
        if reason is None:
            kind = unsure or errors.kind_of(e)
            errors.note(e, kind)
            reason = errors.said(kind)
        return said(reason, unsure is not None)
    return ""


async def on_password(message: Message, state: FSMContext, db: Db, link: Link, **data: Any) -> None:
    await tidy.forget_secret(message)   # первым делом: и негодный пароль в истории чата не остаётся
    got = await dialog.alive(state, wizard.KIND)
    password, why = wizard.password(message.text or "")
    if why:
        await _again(message, state, db, link, got, kb.PASSWORD, why, data)
        return
    box, mail = wizard.draft(got, password), _mail(link)
    try:
        assert message.bot is not None
        async with dialog.acting(state, wizard.KIND), typing(message.bot, message.chat.id):
            checked = await mail.check(box)
            if not checked.ok:
                raise _Out(checked)
            await mail.put(box)
    except _Out as out:
        await _again(message, state, db, link, got, kb.PASSWORD, words.failed(str(out.got.said), str(out.got.why)), data)
        return
    except RemoteError as e:
        said = section.refusal(e, {})
        if said is None:                # исход неизвестен или отказ без своих слов: приглашение на месте, слова — входа
            raise
        await _again(message, state, db, link, got, kb.PASSWORD, said, data)
        return
    await state.clear()
    back = wizard.back(got)
    fail = await _then(link, back)
    await show.back_to_context(message, db, got, mark="" if fail else MARKS.get(back, ""), fail=fail, state=state, link=link,
                               **data)


def make_router() -> Router:
    router = Router(name="admin.settings.mailsetup")
    mine = (F.sec == sections.MAIL) & (F.act == "do")
    router.callback_query(SetCB.filter(mine & (F.key == mailbox_kb.SETUP)))(on_setup)
    router.callback_query(SetCB.filter(mine & (F.key == kb.REDO) & F.val.in_(frozenset(kb.CHANGES))))(on_redo)
    router.message(EmailSetup.address)(on_address)
    router.message(EmailSetup.imap_host)(on_imap)
    router.message(EmailSetup.imap_port)(on_imap_port)
    router.message(EmailSetup.smtp_host)(on_smtp)
    router.message(EmailSetup.smtp_port)(on_smtp_port)
    router.message(EmailSetup.password)(on_password)
    return router


__all__ = ["make_router"]
