"""show.py — помощники показа: одно живое меню в чате, служебные сообщения, приглашения к вводу.

Живое меню — одно на чат: его номер держит хранилище (`store.nav`), при показе нового прежнее гаснет
(кнопки прочь, текст остаётся; меню с итогом первой строкой становится следом из итога и «Скрыть» —
`lists/msgs/retire`). Так старые кнопки нельзя нажать, и линейность экранов не рушится.

Итог действия первой строкой — аргумент `note` помощников показа: показ сам клеит «итог, пустая строка,
экран» и после ответа Telegram кладёт итог в запись сообщения (`store.msgs`), по которой меню потом гаснет
следом. Итог — только через показ: посредник учёта его не угадывает, а склеенный мимо показа итог следа не
даст.
Служебные сообщения (ссылка, файл, инструкция, приглашение к вводу, ввод человека) запоминаются
(`store.content`) и убираются при возврате в меню, чтобы чат не копил секреты и вопросы.

Правка, которую Telegram отверг не из-за «без изменений», значит, что сообщения уже нет (свои
сообщения бот правит без срока) или его текст не правится (подпись к фото): экран уходит новым сообщением,
если правилось живое меню, живым становится новое — иначе следующее меню не погасило бы присланное заново, —
а прежнее гаснет: оставшееся в чате с кнопками, оно было бы вторым меню.

Решений о предмете здесь нет: что показать, решают экраны; здесь только куда и как.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, LinkPreviewOptions, Message

from awgbot.bot import screens
from awgbot.bot.keyboards import common as kb
from awgbot.bot.lists import msgs as tracked
from awgbot.bot.lists.msgs import retire as retiring
from awgbot.bot.lists.msgs import scan
from awgbot.bot.place import Place
from awgbot.bot.store import Db, content, expiry, msgs, nav

log = logging.getLogger(__name__)

# меню и экраны несут ссылки на самого бота (t.me/…): превью-вложение им не нужно никогда
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
# повторное нажатие той же кнопки: экран уже такой, второе меню под ним дублировало бы его
NOT_MODIFIED = "message is not modified"
# предел deleteMessages за один запрос
DELETE_BATCH = 100
# слово роли друга: его выход из выдачи — клавиатура раздела «Друг», общей у каркаса нет
INVITED = "invited"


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
    """Экран с итогом первой строкой через пустую."""
    return f"{note}\n\n{text}" if note else text


async def _remember(db: Db, chat: int, mid: int, answer: object, html: str, markup: InlineKeyboardMarkup | None,
                    note: str) -> None:
    """Итог — в запись сообщения, после ответа Telegram: те же текст, клавиатура и ссылки, что учёл посредник.
    Ответа с датой нет («без изменений») — итог дописывается только в уже заведённую запись: момента отправки
    взять неоткуда, а часы хоста вместо него сдвинули бы срок «Скрыть». Сбой записи — строкой журнала:
    сообщение уже в чате."""
    if not note:
        return
    now = tracked.utc_now()
    try:
        if isinstance(answer, Message):
            await db.run(msgs.put, chat, mid, expiry.iso(answer.date), html, scan.kb_json(markup), scan.keys(html),
                         note, now=now)
            return
        rec = await db.run(msgs.get, chat, mid)
        if rec is not None:
            # сверка с прочитанным и запись — одной транзакцией: снятую между ними запись не воскрешать
            await db.run(msgs.settle, chat, mid, rec, rec.sent, html, scan.kb_json(markup), scan.keys(html),
                         note, now=now)
    except Exception as e:                                 # noqa: BLE001 — сообщение уже в чате
        log.warning("итог меню %d чата %d не записан (%s)", mid, chat, type(e).__name__)


async def dim(bot: Bot, chat: int, mid: int) -> None:
    """Погасить меню: кнопки прочь, текст остаётся. Сообщения нет или оно старое — не страшно."""
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
    except Exception:                                      # noqa: BLE001 — гашение не важнее показа
        pass


async def retire(bot: Bot, db: Db, chat: int, mid: int) -> None:
    """Погасить прежнее меню: с итогом — следом из итога и «Скрыть», без итога — как `dim`."""
    await retiring.retire(bot, db, chat, mid, now=tracked.utc_now())


async def dim_previous(bot: Bot, db: Db, place: Place, keep: int | None = None) -> None:
    """Погасить живое меню чата перед показом нового; keep — сообщение, которое вызывающий уже
    превратил в след: гасить его повторно — гарантированный «без изменений». Живое меню — выданный ключ (QR,
    файл, ссылка с выходом) — удаляется, а гаснет, только если удалить нельзя: погашенное, оно висело бы с ключом
    без кнопок до следующей уборки, а через 48 ч Telegram его уже не удалит. Прочее служебное (приглашение к вводу)
    гаснет, как всякое меню, и ждёт уборки на учёте."""
    prev = await db.run(nav.live, place)
    if prev is None or prev == keep:
        return
    if await db.run(content.take, place.chat, prev):
        await drop(bot, place.chat, prev)
        return
    await retire(bot, db, place.chat, prev)


async def edit(cb: CallbackQuery, db: Db, text: str, markup: InlineKeyboardMarkup | None = None, *,
               note: str = "") -> None:
    """Правка сообщения под нажатой кнопкой; «без изменений» — молча, иная отвергнутая — новым
    сообщением (а было живым меню — живым становится новое), прежнее гаснет. note — итог первой строкой;
    в запись сообщения он ложится только у живого меню: след из итога бывает лишь у меню, которое гасит
    следующее, а итог на прочем сообщении потом превратил бы чужое сообщение в след."""
    bot, place, mid = origin(cb)
    chat = place.chat
    text = noted(note, text)
    live = await db.run(nav.live, place) == mid
    kept = note if live else ""
    try:
        answer = await bot.edit_message_text(text=text, chat_id=chat, message_id=mid, reply_markup=markup,
                                             link_preview_options=NO_PREVIEW)
    except TelegramBadRequest as e:
        if _not_modified(e):
            await _remember(db, chat, mid, None, text, markup, kept)
            return
        sent = await bot.send_message(chat, text, message_thread_id=place.thread, reply_markup=markup,
                                      link_preview_options=NO_PREVIEW)
        await _remember(db, chat, sent.message_id, sent, text, markup, kept)
        if live:
            await db.run(nav.touch, place, sent.message_id)
        # сообщения нет — правка молча откажет; есть (подпись не правится текстом) — с кнопками оно было бы
        # вторым меню над присланным заново
        await retire(bot, db, chat, mid)
        return
    await _remember(db, chat, mid, answer, text, markup, kept)


async def edit_nav(cb: CallbackQuery, db: Db, text: str, markup: InlineKeyboardMarkup | None, *,
                   note: str = "") -> None:
    """Переход по кнопке: сообщение под ней правится и становится живым меню; прежнее живое,
    если это было другое сообщение, гаснет."""
    bot, place, mid = origin(cb)
    # прежнее живое, новое живое и история — одной транзакцией хранилища
    prev = await db.run(nav.touch, place, mid)
    if prev is not None and prev != mid:
        await retire(bot, db, place.chat, prev)
    await edit(cb, db, text, markup, note=note)


async def _send_menu(bot: Bot, db: Db, place: Place, text: str, markup: InlineKeyboardMarkup | None, note: str,
                     keep: int | None = None) -> int:
    """Меню (текст уже с итогом) новым сообщением, прежнее живое гаснет; номер нового."""
    await dim_previous(bot, db, place, keep=keep)
    sent = await bot.send_message(place.chat, text, message_thread_id=place.thread, reply_markup=markup,
                                  link_preview_options=NO_PREVIEW)
    await _remember(db, place.chat, sent.message_id, sent, text, markup, note)
    await db.run(nav.touch, place, sent.message_id)
    return sent.message_id


async def send_menu_to(bot: Bot, db: Db, place: Place, text: str, markup: InlineKeyboardMarkup | None, *,
                       note: str = "") -> int:
    """Меню новым сообщением без входящего сообщения — по событию (старт процесса, уведомление);
    прежнее живое гаснет. Номер нового сообщения."""
    return await _send_menu(bot, db, place, noted(note, text), markup, note)


async def send_menu(message: Message, db: Db, text: str, markup: InlineKeyboardMarkup | None,
                    keep: int | None = None, *, note: str = "") -> None:
    """Меню новым сообщением на место входящего, прежнее живое гаснет — единая точка показа, держит
    «одно живое меню в чате». keep — как у `dim_previous`."""
    await _send_menu(_bot(message), db, Place.of(message), noted(note, text), markup, note, keep=keep)


async def delete_many(bot: Bot, chat: int, ids: Iterable[int]) -> list[int]:
    """Удалить сообщения пачками по 100 одним запросом; пачку роняет один недоступный номер —
    тогда поштучно (каждое на один запрос дольше — 30 меню по одному шли до 10 секунд). Ответ — номера,
    которые не удалились: поштучный путь знает это точно, а принятая пачка считается удалённой целиком —
    неудаляемые номера (старше 48 ч) Telegram в ней пропускает молча. Поэтому сообщение, судьба которого
    важна (живое меню), удаляется отдельным запросом (`drop`)."""
    todo = [int(i) for i in ids if i]
    left: list[int] = []
    for i in range(0, len(todo), DELETE_BATCH):
        chunk = todo[i:i + DELETE_BATCH]
        try:
            await bot.delete_messages(chat_id=chat, message_ids=chunk)
            continue
        except Exception:                                  # noqa: BLE001 — поштучно ниже
            pass
        for mid in chunk:
            try:
                await bot.delete_message(chat_id=chat, message_id=mid)
            except Exception:                              # noqa: BLE001 — старше 48 ч или уже удалено
                left.append(mid)
    return left


async def drop(bot: Bot, chat: int, mid: int) -> None:
    """Убрать меню отдельным запросом (живое — после остальных): пачка промолчала бы, что его не удалила; удалить
    нельзя — хотя бы погасить, иначе рядом с новым меню в чате остались бы два сообщения с кнопками."""
    try:
        await bot.delete_message(chat_id=chat, message_id=mid)
    except Exception:                                      # noqa: BLE001 — гасим ниже
        await dim(bot, chat, mid)


async def purge_menus(bot: Bot, db: Db, place: Place) -> None:
    """Убрать все прошлые меню чата — повторный /start, «начать заново»: стопка прежних панелей
    (пусть и без кнопок) над новой заставляла бы листать историю ради одного живого экрана. Уходит
    и живое меню, ставшее живым мимо истории (завершитель, экран на его месте): иначе с новым меню
    в чате остались бы два сообщения с кнопками. Прошлое меню, которое Telegram удалить не даст (старше
    48 ч), молча остаётся — оно и так погашено; такое живое меню гаснет (`drop`)."""
    ids = await db.run(nav.pop_history, place)
    live = await db.run(nav.live, place)
    await delete_many(bot, place.chat, [i for i in ids if i != live])
    if live is not None:
        await drop(bot, place.chat, live)
        if live not in ids:
            ids.append(live)
    await db.run(nav.set_live, place, None)
    # удаление пачкой посредник не учитывает: итоги удалённых меню снимаются здесь — иначе меню, которое
    # Telegram удалить не дал, следующее гашение превратило бы в след под новой главной
    await db.run(msgs.drop_notes, place.chat, ids, now=tracked.utc_now())


async def _track(db: Db, sent: Message | None, issued: bool = False) -> None:
    if sent is not None:
        await db.run(content.add, Place.of(sent), sent.message_id, issued=issued)


async def ask_here(cb: CallbackQuery, db: Db, state: FSMContext, prompt: str, kind: str,
                   ref: int = 0, **data: Any) -> None:
    """Приглашение к вводу на месте экрана с «Отмена». В память диалога кладётся экран-контекст
    (kind, ref): после ввода или отмены он рисуется заново (`back_to_context`). Само приглашение —
    служебное: убирается вместе с вводом человека."""
    _, place, mid = origin(cb)
    await state.update_data(ctx_kind=kind, ctx_ref=int(ref or 0), **data)
    await edit(cb, db, prompt, kb.cancel_input(kind, ref))
    await db.run(content.add, place, mid)


async def back_to_context(message: Message, db: Db, data: Mapping[str, Any], *, note: str = "",
                          state: FSMContext | None = None, **ctx: Any) -> None:
    """После ввода: убрать приглашение и ввод, показать экран-контекст новым сообщением с итогом
    первой строкой. Экрана нет (объект пропал, старый диалог) — главная роли; нет и её — один итог. Итог
    клеит показ, сборщику экрана он не передаётся. `ctx` — данные обновления как есть: служебные имена снимает
    реестр."""
    place = Place.of(message)
    await cleanup_content(_bot(message), db, place)
    parts = await screens.render(str(data.get("ctx_kind") or "main"), int(data.get("ctx_ref") or 0), ctx,
                                 place=place, state=state)
    if parts is None:
        parts = await screens.render("main", 0, ctx, place=place)
    if parts is None:
        if note:
            await message.answer(note, link_preview_options=NO_PREVIEW)
        return
    await send_menu(message, db, *parts, note=note)


async def keep_input(db: Db, message: Message) -> None:
    """Ввод человека — служебный: уходит вместе с приглашением, когда приходит следующий шаг или возврат."""
    await db.run(content.add, Place.of(message), message.message_id)


async def gone(message: Message, db: Db, state: FSMContext, ctx: dict[str, Any]) -> None:
    """Объект диалога пропал, пока шёл ввод: диалог закрыт, экрана-контекста нет — главная."""
    await state.clear()
    await back_to_context(message, db, {}, state=state, **ctx)


# ── экран после действия ─────────────────────────────────────────────────────
#
# Действие удалось — дальше одно правило у всех разделов: исход говорится всегда, кнопок исполненного действия на
# экране не остаётся; затем — экран-цель; не собрался — главная роли; не собралась и она — остаётся сказанный исход.
# «Не собрался» — и «экрана нет» (объект пропал, список пуст), и отказ чтения: отказ — строкой журнала, входу не
# поднимается — исход человеку уже сказан, а слова входа «не выполнено» были бы неправдой. Между действием и показом
# обработчик сам агента не читает: слова исхода — из ответа действия и прочитанного до него, экран собирает цель.
# Формы — по экрану, как в 4.2.0: «на месте» (`done_here`) — цель на месте нажатого, затем всплывашка исхода; при
# полном отказе на месте нажатого остаётся след без кнопок — итог строкой, а у исхода только всплывашкой — её же
# слова: всплывашка гаснет за секунды, и в чате осталось бы прежнее состояние; «след и новым» (`done_anew`) —
# всплывашка исхода, нажатое — след итога без кнопок, цель новым сообщением ниже. После ввода — `back_to_context`
# (та же цепочка). Итог, который на экране-цели понятен по нему самому (имя объекта в шапке), на главной и в следе
# называет объект сам (`away`): там его не видно.

# цель: сборщик (`None` — экрана нет) или вид реестра с параметром
Target = Callable[[], Awaitable[screens.Parts | None]] | tuple[str, int]


async def _target(target: Target, data: Mapping[str, Any], place: Place, extra: dict[str, Any]) -> screens.Parts | None:
    """Экран-цель; не собрался — `None`."""
    if isinstance(target, tuple):
        return await screens.render(target[0], target[1], data, place=place, **extra)
    try:
        return await target()
    except Exception as e:                                 # noqa: BLE001 — отмена задачи проходит мимо
        log.warning("экран после действия в чате %d не собрался: %s", place.chat, type(e).__name__)
        return None


async def _main(data: Mapping[str, Any], place: Place, extra: dict[str, Any]) -> screens.Parts | None:
    return await screens.render("main", 0, data, place=place, **extra)


async def done_here(cb: CallbackQuery, db: Db, target: Target, data: Mapping[str, Any], *, toast: str = "",
                    alert: bool = False, note: str = "", away: str = "", trace: str = "", **extra: Any) -> None:
    """Действие удалось, форма «на месте»: цель (или главная) на месте нажатого с итогом первой строкой, затем
    всплывашка `toast` (пусто — пустой ответ). Итог на цели — `note`; цель не собралась — `away` (пусто — `note`).
    Не собралось ничего — итог строкой остаётся следом без кнопок; без итога строкой — след `trace` (слова
    всплывашки, HTML), без него нажатое гаснет. `data` — данные обновления как есть, `extra` — что вызывающий
    называет сам."""
    bot, place, mid = origin(cb)
    extra = dict(extra, db=db)
    parts = await _target(target, data, place, extra)
    if parts is None:
        note = away or note
        parts = await _main(data, place, extra)
    if parts is not None:
        await edit(cb, db, *parts, note=note)
    elif note or trace:
        await edit(cb, db, note or trace, None)
    else:
        await dim(bot, place.chat, mid)
    await cb.answer(toast or None, show_alert=alert)


async def done_anew(cb: CallbackQuery, db: Db, trace: str, target: Target, data: Mapping[str, Any], *,
                    toast: str = "", alert: bool = False, **extra: Any) -> None:
    """Действие удалось, форма «след и новым»: всплывашка `toast`, нажатое — след `trace` без кнопок, цель (или
    главная) новым сообщением ниже; не собралось ничего — остаётся след."""
    await cb.answer(toast or None, show_alert=alert)
    await edit(cb, db, trace, None)
    bot, place, mid = origin(cb)
    extra = dict(extra, db=db)
    parts = await _target(target, data, place, extra) or await _main(data, place, extra)
    if parts is not None:
        # след уже без кнопок — второй раз не гасить
        await _send_menu(bot, db, place, *parts, "", keep=mid)


async def show_screen(message: Message, db: Db, kind: str, ref: int = 0, *, new: bool = False,
                      **ctx: Any) -> bool:
    """Экран реестра по ссылке /start <параметр>: команда убирается из чата (она служебная — и
    когда экрана нет), экран — на месте живого меню, как переход по кнопке. new — ссылка из
    уведомления: живое меню может быть далеко выше, экран сразу новым сообщением внизу.
    False — такого экрана нет (чужой объект): вызывающий покажет главную. `ctx` — данные обновления как есть."""
    await forget_secret(message)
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
        answer: object = None
        try:
            answer = await bot.edit_message_text(text=text, chat_id=chat, message_id=live, reply_markup=markup,
                                                 link_preview_options=NO_PREVIEW)
            edited = True
        except TelegramBadRequest as e:
            # «без изменений» — экран уже такой (две ссылки за секунду): второе меню не нужно
            edited = _not_modified(e)
        except Exception:                                  # noqa: BLE001 — сообщение старое или удалено
            edited = False
        if edited:
            # приглашение к вводу было служебным, теперь это экран — уборка его не снесёт; запись —
            # вне попытки правки: её сбой не повод слать второе меню поверх правленого
            await db.run(content.remove, chat, live)
            await _remember(db, chat, live, answer, text, markup, note)
            return
    await _send_menu(bot, db, place, text, markup, note)


async def ask_tracked(message: Message, db: Db, text: str, **kw: Any) -> Message:
    """Промежуточное служебное сообщение (вопрос диалога, переспрос) — запоминается, при возврате
    в меню его сотрёт `cleanup_content`. Итог действия так не шлётся: он остаётся следом."""
    sent = await message.answer(text, **kw)
    await _track(db, sent)
    return sent


async def cleanup_content(bot: Bot, db: Db, place: Place, keep: int | None = None) -> list[int]:
    """Удалить выданные служебные сообщения — при возврате в меню. keep — сообщение под нажатой
    кнопкой: оно станет экраном, а не улетит (его учёт снимается тоже). Удалённое живое меню
    забывается — иначе следующий показ правил бы то, чего в чате нет; неудалённое — гаснет до того, как
    забыто (`drop`): потом его уже никто не погасит. Ответ — номера, бывшие на учёте, с keep: был ли он
    служебным, знает только учёт."""
    held = await db.run(content.pop, place)
    ids = [i for i in held if i != keep]
    live = await db.run(nav.live, place)
    await delete_many(bot, place.chat, [i for i in ids if i != live])
    if live is not None and live in ids:
        await drop(bot, place.chat, live)
    await forget_nav_if(db, place, ids)
    return held


async def drop_pressed(cb: CallbackQuery, db: Db) -> None:
    """Служебное сообщение под нажатой кнопкой, которое экраном не станет (QR, файл: текста у них нет), уходит
    отдельным запросом; удалить нельзя — гаснет. Живым меню оно перестаёт быть в обоих случаях: погашенное уже не
    меню, а гасить его второй раз при показе нового — лишний запрос."""
    bot, place, mid = origin(cb)
    await drop(bot, place.chat, mid)
    await forget_nav_if(db, place, mid)


async def forget_nav_if(db: Db, place: Place, deleted: int | Iterable[int]) -> None:
    """Живое меню среди удалённых — указатель прочь, его итог из записи — тоже."""
    gone = {int(deleted)} if isinstance(deleted, int) else {int(i) for i in deleted}
    live = await db.run(nav.live, place)
    if live is not None and live in gone:
        await db.run(nav.set_live, place, None)
        await db.run(msgs.drop_note, place.chat, live, now=tracked.utc_now())


async def content_finisher(message: Message, db: Db, text: str, role: str,
                           markup: InlineKeyboardMarkup | None = None) -> None:
    """Завершитель под выданным содержимым: что выше и что делать, и выход. Становится живым меню
    (прежнее гаснет) и сам — служебным: убирается при возврате вместе с содержимым. Выход по
    умолчанию — «в меню» роли; у друга выход свой (раздел «Друг»), поэтому markup обязателен."""
    if markup is None:
        if role == INVITED:
            raise ValueError("invited: finisher markup is required")
        markup = kb.to_menu()
    await content_out(message, db, lambda: message.answer(text, reply_markup=markup))


async def content_out(message: Message, db: Db, send: Callable[[], Awaitable[Message]], *,
                      live: bool = True, dim_after: bool = False, issued: bool = False) -> Message:
    """Присланное содержимое (ссылка, файл, QR, завершитель) в чат `message` — служебное: уходит уборкой при
    возврате в меню. С выходом (`live`) оно ещё и живое меню: прежнее живое гаснет, присланное становится живым.
    Прежнее гаснет до отправки, а с `dim_after` — после неё: выдача конфига может сорваться на отправке, и тогда
    человек остаётся с кнопками прежнего меню, а не с погашенным. `issued` — присланное несёт ключ (ссылка, QR, файл
    конфигурации): уходя из живого меню, оно удаляется, а не гаснет (`dim_previous`). Ответ — присланное сообщение."""
    bot, place = _bot(message), Place.of(message)
    if live and not dim_after:
        await dim_previous(bot, db, place)
    sent = await send()
    if live:
        if dim_after:
            await dim_previous(bot, db, place)
        # живым — без истории меню: выход под содержимым уходит уборкой служебных, а не повторным /start
        await db.run(nav.set_live, place, sent.message_id)
    await _track(db, sent, issued)
    return sent


async def forget_secret(message: Message) -> None:
    """Убрать из чата присланное человеком: содержимое уже в памяти, а в истории Telegram оно
    осталось бы навсегда (токен, пароль, ключ, файл копии). Не удалось — молча."""
    try:
        await _bot(message).delete_message(chat_id=message.chat.id, message_id=message.message_id)
    except Exception:                                      # noqa: BLE001 — старше 48 ч или уже удалено
        pass


async def drop_message(cb: CallbackQuery, db: Db | None = None) -> None:
    """Удалить сообщение под кнопкой (перед выдачей содержимого: прежнее меню не должно висеть над
    ним); удалить нельзя — хотя бы погасить. С db — удалённое живое меню забывается."""
    bot, place, mid = origin(cb)
    try:
        await bot.delete_message(chat_id=place.chat, message_id=mid)
    except Exception:                                      # noqa: BLE001 — гасим ниже
        await dim(bot, place.chat, mid)
        return
    if db is not None:
        await forget_nav_if(db, place, mid)


__all__ = ["NO_PREVIEW", "Target", "ask_here", "ask_tracked", "back_to_context", "cleanup_content",
           "content_finisher", "content_out", "delete_many", "dim", "dim_previous", "done_anew", "done_here",
           "drop", "drop_message", "drop_pressed", "edit", "edit_nav", "forget_nav_if", "forget_secret", "gone", "keep_input", "noted",
           "origin", "purge_menus", "retire", "send_menu", "send_menu_to", "show_parts", "show_screen"]
