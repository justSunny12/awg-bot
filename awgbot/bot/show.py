"""show.py — помощники показа: одно живое меню в чате, служебные сообщения, приглашения к вводу.

Живое меню — одно на чат: его номер держит хранилище (`store.nav`), при показе нового прежнее удаляется, а
нельзя (старше 48 часов) — остаётся текстом без кнопок (`lists/msgs/retire`). Так старые кнопки нельзя нажать, и
линейность экранов не рушится. Исход действия говорит `tell`: всплывашкой, а без живого ответа на нажатие —
подсветкой или слоем на хозяине; итог первой строкой (`note`) остаётся только у экранов прежнего вида (`noted`).

Служебные сообщения (ссылка, файл, инструкция, приглашение к вводу, ввод человека) запоминаются
(`store.content`) и убираются при возврате в меню (`tidy`), чтобы чат не копил секреты и вопросы.

Правка, которую Telegram отверг не из-за «без изменений», значит, что сообщения уже нет (свои
сообщения бот правит без срока) или его текст не правится (подпись к фото): экран уходит новым сообщением,
если правилось живое меню, живым становится новое — иначе следующее меню не убрало бы присланное заново, —
а прежнее уходит: оставшееся в чате с кнопками, оно было бы вторым меню.

Решений о предмете здесь нет: что показать, решают экраны; здесь только куда и как.
"""
from __future__ import annotations

import html as _html
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any, cast

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from awgbot.bot import screens, tidy
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards import common as kb
from awgbot.bot.lists.msgs.retire import drop, mute
from awgbot.bot.place import Place
from awgbot.bot.store import Db, content, msgs, nav, shown
from awgbot.bot.tg import answers, body
from awgbot.bot.tg.body import NO_PREVIEW
from awgbot.render import chat as chat_words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail as fail_line, toast_cap

log = logging.getLogger(__name__)
# итог действия, которого человек не увидит: у богатого экрана строки итога нет, а всплывашки, подсветки и отказа
# обработчик не назвал
LOST = "outcome not told"
# слово роли гостя: экраны и главная у него свои
INVITED = "invited"

# повторное нажатие той же кнопки: экран уже такой, второе меню под ним дублировало бы его
NOT_MODIFIED = "message is not modified"


def origin(cb: CallbackQuery) -> tuple[Bot, Place, int]:
    """(бот, место, сообщение) нажатия: сообщение под нажатой кнопкой."""
    msg, bot = cb.message, cb.bot
    if msg is None or bot is None:
        raise RuntimeError("callback query without a message or a bot")
    return bot, Place.of(msg), msg.message_id


def _bot(message: Message) -> Bot:
    if message.bot is None:
        raise RuntimeError("message is not bound to a bot")
    return message.bot


def _not_modified(e: TelegramBadRequest) -> bool:
    return NOT_MODIFIED in str(e)


def noted(note: str, text: str) -> str:
    """Экран с итогом первой строкой через пустую — только экран прежнего вида (тело без блоков): у богатого исход
    говорит `tell`, а подсвечивать в прежнем нечего. Единственное место этой ветки; уходит вместе с последним экраном
    прежнего вида."""
    return f"{note}\n\n{text}" if note and not rich.is_page(text) else text


async def dim(bot: Bot, chat: int, mid: int, markup: InlineKeyboardMarkup | None = None) -> None:
    """Снять кнопки под сообщением, которое остаётся (уведомление с исполненным действием): текст и двери в нём —
    прежние, под ним — только `markup`. Сообщения нет или оно старое — не страшно."""
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=markup)
    except Exception:                                      # noqa: BLE001 — гашение не важнее показа
        pass


async def sweep_keys(bot: Bot, db: Db, place: Place, screen: int) -> None:
    """Выданное (ключ, код приглашения) уходит из чата со следующим же экраном: `screen` — сообщение, на котором
    экран сменился. Лежащее выше — прочь; само оно, если было выданным, теперь экран и с учёта снято. Присланное
    ниже — только что выданное под новым шагом — остаётся до следующего экрана или ночи (`bot/issued.py`)."""
    keys = [k for k in await db.run(content.take_keys, place, screen) if k != screen]
    if keys:
        await tidy.delete_many(bot, place.chat, keys)


async def leave(bot: Bot, db: Db, place: Place, prev: int) -> None:
    """Прежнее живое меню `prev` уходит из чата вместе с ключами выше него; служебное (выданный ключ, приглашение к
    вводу) — и с учёта: уборке его больше не искать. Учёт — одним заходом."""
    await _gone(bot, db, place, prev, await db.run(content.leave, place, prev))


async def _gone(bot: Bot, db: Db, place: Place, prev: int | None, keys: list[int], keep: int | None = None) -> None:
    """Из чата — выданное `keys`, снятое с учёта, затем прежнее живое меню `prev`, если это не `keep` (его вызывающий
    уже превратил в след)."""
    if keys:
        await tidy.delete_many(bot, place.chat, keys)
    if prev is not None and prev != keep:
        await drop(bot, db, place.chat, prev)


async def _folds(db: Db, chat: int, mid: int, html: str, data: str) -> str:
    """Правка закрывает раскрываемые блоки, а о раскрытии бот не узнаёт: раскрытым приходит тот, в котором нажали
    (`rich.reopened`). Что стояло в сообщении — из записи учёта; без блоков в новом теле её не читаем."""
    if not rich.has_fold(html):
        return html
    try:
        rec = await db.run(msgs.get, chat, mid)
    except Exception as e:                                 # noqa: BLE001 — закрытый блок не повод терять экран
        log.warning("запись меню %d чата %d не прочитана (%s)", mid, chat, type(e).__name__)
        return html
    return html if rec is None else rich.reopened(html, rec.html, data)


async def edit(cb: CallbackQuery, db: Db, text: str, markup: InlineKeyboardMarkup | None = None, *,
               note: str = "", same: bool = False) -> None:
    """Правка сообщения под нажатой кнопкой; «без изменений» — молча, иная отвергнутая — новым
    сообщением (а было живым меню — живым становится новое), прежнее уходит. note — итог первой строкой; `same` —
    шаг того же экрана (гайд): выданное над ним остаётся."""
    bot, place, mid = origin(cb)
    chat = place.chat
    text = noted(note, text)
    try:
        await body.edit(bot, chat, mid, await _folds(db, chat, mid, text, cb.data or ""), markup)
    except TelegramBadRequest as e:
        if _not_modified(e):
            return
        live = await db.run(nav.live, place) == mid
        sent = await body.send(bot, place, text, markup)
        if live:
            await db.run(nav.touch, place, sent.message_id)
        # сообщения нет — правка молча откажет; есть (подпись не правится текстом) — с кнопками оно было бы
        # вторым меню над присланным заново
        await drop(bot, db, chat, mid)
        if live and not same:
            await sweep_keys(bot, db, place, mid)
        return
    # правка прошла — живое ли это меню и выданное над ним узнаются одним заходом: обычное нажатие ходит в базу
    # один раз, а «без изменений» — ни разу
    keys = await db.run(shown.edited, place, mid, not same)
    if keys:
        await tidy.delete_many(bot, chat, keys)


async def edit_nav(cb: CallbackQuery, db: Db, text: str, markup: InlineKeyboardMarkup | None, *,
                   note: str = "", same: bool = False) -> None:
    """Переход по кнопке: сообщение под ней правится и становится живым меню; прежнее живое,
    если это было другое сообщение, уходит. `same` — как у `edit`."""
    bot, place, mid = origin(cb)
    # прежнее живое, новое живое и история — одной транзакцией хранилища
    prev = await db.run(nav.touch, place, mid)
    if prev is not None and prev != mid:
        await leave(bot, db, place, prev)
    await edit(cb, db, text, markup, note=note, same=same)


async def _send_menu(bot: Bot, db: Db, place: Place, text: str, markup: InlineKeyboardMarkup | None,
                     keep: int | None = None, silent: bool = False, issued: bool = False, same: bool = False) -> Message:
    """Меню (текст уже с итогом) новым сообщением; ответ — оно. Прежнее живое уходит после отправки: сорвалась
    она — человек остаётся с прежним меню, а не без всякого. Новое живое, история, учёт прежнего и выданного над
    ним, а с `issued` — и учёт нового как выданного (`shown.turn`) — одним заходом и одной транзакцией сразу после
    отправки; удаление из чата — после неё. keep — сообщение, которое вызывающий уже превратил в след: уходит
    только выданное над ним. same — шаг того же экрана (гайд): выданное остаётся."""
    sent = await body.send(bot, place, text, markup, silent=silent)
    prev, keys = await db.run(shown.turn, place, sent.message_id, keep=keep, held=_moment(sent) if issued else None,
                              same=same)
    await _gone(bot, db, place, prev, keys, keep)
    return sent


async def send_menu_to(bot: Bot, db: Db, place: Place, text: str, markup: InlineKeyboardMarkup | None, *,
                       note: str = "", keep: int | None = None, silent: bool = False, same: bool = False) -> int:
    """Меню новым сообщением без входящего сообщения — по событию (старт процесса, уведомление);
    прежнее живое уходит (keep, same — как у `_send_menu`). Номер нового сообщения."""
    return (await _send_menu(bot, db, place, noted(note, text), markup, keep=keep, silent=silent, same=same)).message_id


async def send_issued(bot: Bot, db: Db, place: Place, text: str, markup: InlineKeyboardMarkup | None) -> int:
    """Экран с секретом (код приглашения) новым меню: на учёте выданного, как ключ, — уходит со следующим же экраном
    или ночью. Номер сообщения. Отметка выдачи ложится той же транзакцией, что и новое живое меню, — до удаления
    прежнего из чата."""
    sent = await _send_menu(bot, db, place, text, markup, issued=True)
    return sent.message_id


async def send_menu(message: Message, db: Db, text: str, markup: InlineKeyboardMarkup | None,
                    keep: int | None = None, *, note: str = "") -> None:
    """Меню новым сообщением на место входящего, прежнее живое уходит — единая точка показа, держит
    «одно живое меню в чате». keep — как у `_send_menu`."""
    await _send_menu(_bot(message), db, Place.of(message), noted(note, text), markup, keep=keep)


def _moment(sent: Message) -> int:
    """Момент выдачи, секунды: отправка по часам Telegram."""
    return int(sent.date.timestamp())


def _over(parts: screens.Parts | None, layer: Iterable[str]) -> str:
    """Тело со слоем: хозяин и слой под чертой, панель хозяина снята. Хозяина нет (не собрался, экран прежнего вида
    без блоков) — один слой."""
    if parts is None or not rich.is_page(parts[0]):
        return "".join(layer)
    return rich.layered(parts[0], *layer)


async def over(cb: CallbackQuery, db: Db, kind: str, ref: int, layer: Iterable[str], data: Mapping[str, Any],
               host: screens.Parts | None = None, **extra: Any) -> None:
    """Слой (вопрос, выбор) поверх экрана-хозяина (`kind`, `ref`) реестра. Нажатое — живое меню: хозяин со слоем на
    его месте; иначе (кнопка уведомления) — новым живым меню внизу, уведомление остаётся как есть: оно не место.
    `layer` — блоки слоя вместе с его кнопками; `data` — данные обновления как есть, `extra` — что вызывающий
    называет сам. `host` — хозяин, уже собранный вызывающим по прочитанному для слоя: второй раз его не читают."""
    bot, place, mid = origin(cb)
    parts = host if host is not None else await screens.render(kind, ref, data, place=place, db=db, **extra)
    text = _over(parts, layer)
    if await db.run(nav.live, place) == mid:
        await edit(cb, db, text, None)
    else:
        await _send_menu(bot, db, place, text, None)


def _cancel(kind: str, ref: int) -> str:
    return rich.row(rich.button(chat_words.CANCEL, CancelCB(kind=kind, ref=ref).pack()))


async def _asking(db: Db, place: Place, mid: int | None) -> None:
    """Живое меню (нет его — сообщение `mid`) стало приглашением к вводу — служебное, пока ввод не кончится."""
    live = await db.run(nav.live, place)
    asked = mid if live is None else live
    if asked is not None:
        await db.run(content.add, place, asked)


async def ask_over(cb: CallbackQuery, db: Db, state: FSMContext, prompt: Iterable[str], kind: str, ref: int,
                   data: Mapping[str, Any], host: screens.Parts | None = None, **keep: Any) -> None:
    """Ввод слоем поверх экрана-хозяина (`over`): блоки `prompt` и ряд «Отмена». В память диалога кладутся хозяин —
    после ввода или отмены он рисуется заново (`back_to_context`) — и `keep`. Нажатое в хозяине (шаг пути, панель)
    ввод отменяет."""
    ref = int(ref or 0)
    await state.update_data(ctx_kind=kind, ctx_ref=ref, **keep)
    await over(cb, db, kind, ref, (*prompt, _cancel(kind, ref)), data, host, state=state)
    _, place, mid = origin(cb)
    await _asking(db, place, mid)


async def over_typed(message: Message, db: Db, kind: str, ref: int, layer: Iterable[str], data: Mapping[str, Any],
                     **extra: Any) -> None:
    """Следующий шаг после ввода — выбор слоем (`over`) на месте приглашения; ввод человека и переспросы убраны. Сам
    шаг не служебный: вводить в нём нечего. `data` — данные обновления как есть, `extra` — что вызывающий называет сам."""
    bot, place = _bot(message), Place.of(message)
    await tidy.cleanup_content(bot, db, place, keep=await db.run(nav.live, place))
    parts = await screens.render(kind, ref, data, place=place, db=db, **extra)
    await show_parts(message, db, _over(parts, layer), None)


async def ask_typed(message: Message, db: Db, kind: str, ref: int, prompt: Iterable[str], data: Mapping[str, Any],
                    **extra: Any) -> None:
    """Следующий шаг после ввода — снова ввод: слой `prompt` с «Отмена» на месте прежнего приглашения. Хозяин слоя в
    памяти диалога — с первого шага (`ask_over`)."""
    await over_typed(message, db, kind, ref, (*prompt, _cancel(kind, ref)), data, **extra)
    await _asking(db, Place.of(message), None)


async def ask_here(cb: CallbackQuery, db: Db, state: FSMContext, prompt: str, kind: str,
                   ref: int = 0, **data: Any) -> None:
    """Приглашение к вводу на месте экрана с «Отмена» — у экранов прежнего вида, без блоков. В память диалога
    кладётся экран-контекст (kind, ref): после ввода или отмены он рисуется заново (`back_to_context`). Само
    приглашение — служебное: убирается вместе с вводом человека."""
    _, place, mid = origin(cb)
    await state.update_data(ctx_kind=kind, ctx_ref=int(ref or 0), **data)
    await edit(cb, db, prompt, kb.cancel_input(kind, ref))
    await db.run(content.add, place, mid)


async def back_to_context(message: Message, db: Db, data: Mapping[str, Any], *, note: str = "",
                          mark: str | tuple[str, ...] = "", fail: str = "", again: Iterable[str] = (), state: FSMContext | None = None,
                          **ctx: Any) -> None:
    """После ввода: ввод человека и переспросы убраны, экран-контекст — на месте живого меню, где стояло
    приглашение, и исход на нём (`tell`: `mark`, `fail`, `again`; у экрана прежнего вида — `note` первой строкой).
    Отказ без `again` закрывает ввод (`state`); с ним ввод жив, приглашение снова служебное. Экрана нет (объект
    пропал, старый диалог) — главная роли; нет и её — приглашение убрано, один итог. Исход клеит показ, сборщику
    экрана он не передаётся. `ctx` — данные обновления как есть: служебные имена снимает реестр."""
    bot, place = _bot(message), Place.of(message)
    live = await db.run(nav.live, place)
    held = await tidy.cleanup_content(bot, db, place, keep=live)
    kind, ref = str(data.get("ctx_kind") or "main"), int(data.get("ctx_ref") or 0)
    parts = await screens.render(kind, ref, ctx, place=place, state=state)
    if parts is None:
        kind, ref, mark = "main", 0, ""
        parts = await screens.render("main", 0, ctx, place=place)
    if parts is not None:
        again = tuple(again) if fail else ()
        if fail and not again and state is not None:
            await state.clear()
        if await tell(message, db, parts, mark=mark, fail=fail, again=again, back=(kind, ref), note=note) and again:
            asked = await db.run(nav.live, place)
            if asked is not None:
                await db.run(content.add, place, asked)
        return
    if live is not None and live in held:
        await drop(bot, db, place.chat, live)
        await tidy.forget_nav_if(db, place, live)
    if note:
        await message.answer(note, link_preview_options=NO_PREVIEW)


def _refusal(words: str, again: tuple[str, ...], back: CancelCB) -> tuple[str, ...]:
    """Слой отказа без нажатия: «⚠️ …» над подсказкой `again` — ввод можно повторить; подсказки нет — причина и
    «Закрыть»: повторять нельзя или нечего (исход неизвестен, прав нет, объекта нет)."""
    warn = rich.para(_html.escape(fail_line(words), quote=False))
    if again:
        return warn, *again, rich.row(rich.button(chat_words.CANCEL, back.pack()))
    return warn, rich.row(rich.button(chat_words.CLOSE, back.pack()))


async def tell(event: CallbackQuery | Message, db: Db, parts: screens.Parts, *, toast: str = "", alert: bool = False,
               mark: str | tuple[str, ...] = "", fail: str = "", again: tuple[str, ...] = (), back: tuple[str, int] = ("main", 0),
               note: str = "", new: bool = False) -> bool:
    """Исход на перечитанном хозяине `parts` — один способ на весь бот. Ответ на нажатие ещё свободен — хозяин как
    есть, затем всплывашка `toast`, отказ `fail` — окном. Ответ взят (сторож, `tg/answers`) или нажатия нет (ввод
    текстом) — удача подсветкой значения строки с подписью `mark` (их бывает несколько), отказ — слоем на хозяине
    (`_refusal`; `back` — хозяин для его кнопки); удалось не всё — и то, и другое. Человек после этого уже нажал или написал другое — без подсветки и слоя: они легли бы на
    чужой экран. Отказ, который ни окном, ни слоем не сказан, — сообщением «⚠️ …» (`answers.late`, `answers.say`).
    Нажатое — на его месте, с `new` — новым меню внизу; после ввода — на месте живого меню. `note` — итог первой
    строкой у экрана прежнего вида (`noted`), и отказ он тогда говорит за `fail`. Ответ — слой положен."""
    text, markup = parts[0], cast("InlineKeyboardMarkup | None", parts[1])
    fail = fail[:1].upper() + fail[1:]                       # причины сервисы отдают со строчной, а отказ — предложение
    press = event if isinstance(event, CallbackQuery) else None
    if note and not rich.is_page(text):
        fail = ""                                            # прежний вид говорит отказ той же строкой итога
    elif note and not (toast or mark or fail):
        log.warning("%s: итог назван только строкой прежнего вида, а экран — новый", LOST)
    said = press is not None and answers.take(press.id)
    layer = bool(fail) and not said and rich.is_page(text) and answers.latest(event)
    if not said and answers.latest(event):
        for label in (mark,) if isinstance(mark, str) else mark:
            text = rich.marked(text, label)
    if layer:
        text, markup = rich.layered(text, *_refusal(fail, again, CancelCB(kind=back[0], ref=back[1]))), None
    if press is None:
        await show_parts(cast(Message, event), db, text, markup, note=note)
    elif new:
        bot, place, _ = origin(press)
        await _send_menu(bot, db, place, noted(note, text), markup)
    else:
        await edit(press, db, text, markup, note=note)
    if said and press is not None:
        await press.answer(toast_cap(fail) if fail else toast or None, show_alert=alert or bool(fail))
    elif fail and not layer:
        if press is not None:
            await answers.late(origin(press)[0], press.id, toast_cap(fail))
        else:
            await answers.say(_bot(cast(Message, event)), cast(Message, event).chat.id, fail)
    return layer


async def keep_input(db: Db, message: Message) -> None:
    """Ввод человека — служебный: уходит вместе с приглашением, когда приходит следующий шаг или возврат."""
    await db.run(content.add, Place.of(message), message.message_id)


async def gone(message: Message, db: Db, state: FSMContext, ctx: dict[str, Any]) -> None:
    """Объект диалога пропал, пока шёл ввод: диалог закрыт, экрана-контекста нет — главная."""
    await state.clear()
    await back_to_context(message, db, {}, state=state, **ctx)


async def show_screen(message: Message, db: Db, kind: str, ref: int = 0, *, new: bool = False,
                      **ctx: Any) -> bool:
    """Экран реестра по ссылке /start <параметр>: команда убирается из чата (она служебная — и
    когда экрана нет), экран — на месте живого меню, как переход по кнопке. new — ссылка из
    уведомления: живое меню может быть далеко выше, экран сразу новым сообщением внизу.
    False — такого экрана нет (чужой объект): вызывающий покажет главную. `ctx` — данные обновления как есть."""
    await tidy.forget_secret(message)
    parts = await screens.render(kind, ref, ctx, place=Place.of(message))
    if parts is None:
        return False
    text, markup = parts
    await show_parts(message, db, text, markup, new=new)
    return True


async def show_parts(message: Message, db: Db, text: str, markup: InlineKeyboardMarkup | None, *,
                     new: bool = False, note: str = "") -> None:
    """Готовый экран на месте живого меню или, с new, новым сообщением; note — итог первой строкой."""
    bot, place = _bot(message), Place.of(message)
    chat = place.chat
    text = noted(note, text)
    live = None if new else await db.run(nav.live, place)
    if live is not None:
        try:
            await body.edit(bot, chat, live, await _folds(db, chat, live, text, ""), markup)
            edited = True
        except TelegramBadRequest as e:
            # «без изменений» — экран уже такой (две ссылки за секунду): второе меню не нужно
            edited = _not_modified(e)
        except Exception:                                  # noqa: BLE001 — сообщение старое или удалено
            edited = False
        if edited:
            # приглашение к вводу было служебным, теперь это экран — уборка его не снесёт, а выданное над ним
            # уходит; запись — одним заходом вне попытки правки: её сбой не повод слать второе меню поверх правленого
            keys = await db.run(content.leave, place, live)
            if keys:
                await tidy.delete_many(bot, chat, keys)
            return
    await _send_menu(bot, db, place, text, markup)


async def ask_tracked(message: Message, db: Db, text: str, **kw: Any) -> Message:
    """Промежуточное служебное сообщение (вопрос диалога, переспрос) — запоминается, при возврате
    в меню его сотрёт `cleanup_content`. Итог действия так не шлётся: он остаётся следом."""
    sent = await message.answer(text, **kw)
    await db.run(content.add, Place.of(sent), sent.message_id)
    return sent


async def drop_pressed(cb: CallbackQuery, db: Db) -> None:
    """Служебное сообщение под нажатой кнопкой, которое экраном не станет (QR, файл: текста у них нет), уходит
    отдельным запросом; удалить нельзя — гаснет. Живым меню оно перестаёт быть в обоих случаях: погашенное уже не
    меню, а гасить его второй раз при показе нового — лишний запрос."""
    bot, place, mid = origin(cb)
    await drop(bot, db, place.chat, mid)
    await tidy.forget_nav_if(db, place, mid)


async def content_out(message: Message, db: Db, send: Callable[[], Awaitable[Message]], *,
                      live: bool = True, issued: bool = False, gone: int | None = None) -> Message:
    """Присланное содержимое (ссылка, файл, QR, приглашение) в чат `message` — служебное: уходит уборкой при
    возврате в меню. С выходом (`live`) оно ещё и живое меню; прежнее уходит после отправки: выдача конфига может
    сорваться на ней, и тогда человек остаётся с прежним меню. `issued` — присланное несёт секрет (ключ,
    код приглашения): он уходит со следующим же экраном (`sweep_keys`), а не дождался его — ночью. `gone` — нажатое,
    которое вызывающий уже удалил (`issue.vacate`): указатель на него снимается здесь же. Новое живое, учёт
    присланного с отметкой выдачи и учёт прежнего — одной транзакцией сразу после отправки, до удаления прежнего
    из чата: падение между отправкой и записью теряет ключ из уборки на возможно короткое время. Ответ — присланное
    сообщение."""
    bot, place = _bot(message), Place.of(message)
    sent = await send()
    # живым — без истории меню: выход под содержимым уходит уборкой служебных, а не повторным /start
    prev, keys = await db.run(shown.turn, place, sent.message_id, live=live, history=False,
                              held=_moment(sent) if issued else 0, gone=gone)
    await _gone(bot, db, place, prev, keys)
    return sent


async def below(bot: Bot, db: Db, place: Place, *texts: tuple[str, InlineKeyboardMarkup | None]) -> None:
    """Выданное с кодом и пояснения к нему — под живым меню, которое остаётся: первым идёт код. Прежние служебные чата (код
    в них мог быть погашен) уходят после отправки нового: сорвалась она — чат остаётся как был."""
    sent = [await body.send(bot, place, text, markup) for text, markup in texts]
    await tidy.cleanup_content(bot, db, place, keep=await db.run(nav.live, place))
    for n, one in enumerate(sent):
        await db.run(content.add, place, one.message_id, issued=0 if n else _moment(one))


async def drop_message(cb: CallbackQuery, db: Db) -> None:
    """Удалить сообщение под кнопкой (перед выдачей содержимого: прежнее меню не должно висеть над
    ним) — и забыть, если оно было живым меню; удалить нельзя — хотя бы погасить."""
    bot, place, mid = origin(cb)
    try:
        await bot.delete_message(chat_id=place.chat, message_id=mid)
    except Exception:                                      # noqa: BLE001 — гасим ниже
        await mute(bot, db, place.chat, mid)
        return
    await tidy.forget_nav_if(db, place, mid)


__all__ = ["NO_PREVIEW", "ask_here", "ask_over", "ask_tracked", "ask_typed", "back_to_context", "below", "content_out",
           "dim", "drop", "drop_message", "drop_pressed", "edit", "edit_nav", "gone", "keep_input",
           "leave", "mute", "noted", "origin", "over", "over_typed", "send_menu", "send_menu_to", "send_issued", "show_parts",
           "show_screen", "sweep_keys", "tell"]
